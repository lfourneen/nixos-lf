package route

import (
	"context"
	"encoding/json"
	"strings"
	"sync/atomic"
	"testing"

	"github.com/metacubex/http"
	"github.com/metacubex/mihomo/adapter"
	"github.com/metacubex/mihomo/adapter/outboundgroup"
	"github.com/metacubex/mihomo/component/lfguard"
	C "github.com/metacubex/mihomo/constant"
	P "github.com/metacubex/mihomo/constant/provider"
)

type lfSelectionProvider struct{ lfDelayFixtureProvider }

func (lfSelectionProvider) Version() uint32 { return 1 }

func TestLFManagedRecoveryTestsOnlyApprovedLeafObjects(t *testing.T) {
	selector := func(name string, members ...C.Proxy) C.Proxy {
		provider := lfSelectionProvider{lfDelayFixtureProvider{proxies: members}}
		group, err := outboundgroup.NewSelector(outboundgroup.GroupCommonOption{Name: name},
			outboundgroup.SelectorOption{}, members[0], []P.ProxyProvider{provider})
		if err != nil {
			t.Fatal(err)
		}
		return adapter.NewProxy(group)
	}
	var started atomic.Int32
	leaf := &lfDelayFixtureProxy{name: "a", started: &started}
	remote := selector("lf-remote", leaf)
	group := selector("application", &lfDelayFixtureProxy{name: "a"}, remote, leaf, leaf)
	if leaves, batch := lfRecoveryLeaves(group, remote); !batch || len(leaves) != 1 || leaves[0] != leaf {
		t.Fatal("recovery must exclude other objects, nested selectors and duplicates")
	}
	if leaves, batch := lfRecoveryLeaves(leaf, remote); batch || len(leaves) != 1 || leaves[0] != leaf {
		t.Fatal("direct remote member was refused")
	}
	defer lfguard.Configure(nil)
	for _, fixed := range []bool{false, true} {
		if err := lfguard.Configure(map[string]any{
			"prefixes": []string{"10.0.0.0/8"}, "delay-test-url": "https://probe.fixture/delay",
			"require-protected-node-transport": true, "proxy-only": fixed,
		}, "https://203.0.113.53/dns-query"); err != nil {
			t.Fatal(err)
		}
		if ok := lfguard.MeasureRecoverySession(context.Background(), leaf, lfguard.SingleSessionTimeout).Delay > 0; ok == fixed {
			t.Fatal("unexpected recovery eligibility")
		}
	}
	if started.Load() != 1 {
		t.Fatal("fixed exit sampled a remote node")
	}
}

func TestLFManagedSelectorTrialRespectsOperatorSelectingTheSameLeaf(t *testing.T) {
	for _, name := range []string{"lf-remote", "lf-dns"} {
		t.Run(name, func(t *testing.T) { testLFTrial(t, name) })
	}
}

func testLFTrial(t *testing.T, name string) {
	provider := lfSelectionProvider{lfDelayFixtureProvider{proxies: []C.Proxy{
		lfDelayFixtureProxy{name: "a"}, lfDelayFixtureProxy{name: "b"},
	}}}
	selector, err := outboundgroup.NewSelector(outboundgroup.GroupCommonOption{Name: name},
		outboundgroup.SelectorOption{DefaultSelected: "a"}, provider.proxies[0], []P.ProxyProvider{provider})
	if err != nil {
		t.Fatal(err)
	}
	proxy := adapter.NewProxy(selector)
	t.Cleanup(func() {
		selections.Lock()
		defer selections.Unlock()
		if state := selections.slots[proxy.Name()]; state != nil {
			state.advance()
			delete(selections.slots, proxy.Name())
		}
	})
	call := func(method, action, token string, root bool, status int) string {
		t.Helper()
		body, _ := json.Marshal(map[string]string{"action": action, "token": token, "name": "b"})
		req, err := http.NewRequest(method, "/proxies/"+name+"/selection", strings.NewReader(string(body)))
		if err != nil {
			t.Fatal(err)
		}
		ctx := context.WithValue(req.Context(), CtxKeyProxy, C.Proxy(proxy))
		ctx = context.WithValue(ctx, lfControllerRoot{}, root)
		response := &lfPolicyRecorder{}
		lfSelection(response, req.WithContext(ctx))
		if response.code != status {
			t.Fatalf("%s %s: got status %d, expected %d: %s", method, action, response.code, status, response.body.String())
		}
		var result struct{ Token string }
		if response.code == 0 && json.Unmarshal(response.body.Bytes(), &result) != nil {
			t.Fatal(response.body.String())
		}
		return result.Token
	}
	call(http.MethodGet, "", "", false, http.StatusForbidden)
	initial := call(http.MethodGet, "", "", true, 0)
	if name == "lf-remote" {
		call(http.MethodPut, "trial", initial, true, http.StatusForbidden)
		if selector.Now() != "a" {
			t.Fatal("unproven exit reached the live selector")
		}
		return
	}
	first := call(http.MethodPut, "trial", initial, true, 0)
	next := call(http.MethodPut, "rollback", first, true, 0)
	if selector.Now() != "a" {
		t.Fatal("failed trial did not restore original selection")
	}
	second := call(http.MethodPut, "trial", next, true, 0)
	unlock := lfLockSelection(proxy)
	err = selector.Set("b") // The user explicitly selects the provisional value.
	lfChangedSelection(proxy)
	unlock()
	if err != nil {
		t.Fatal(err)
	}
	call(http.MethodPut, "rollback", second, true, http.StatusConflict)
	call(http.MethodPut, "commit", second, true, http.StatusConflict)
	if selector.Now() != "b" {
		t.Fatal("the stale trial overrode the operator choice")
	}
}
