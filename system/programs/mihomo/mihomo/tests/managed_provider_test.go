package provider

import (
	"context"
	"fmt"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"sync/atomic"
	"testing"
	"testing/synctest"
	"time"

	"github.com/metacubex/mihomo/common/utils"
	"github.com/metacubex/mihomo/component/lfguard"
	"github.com/metacubex/mihomo/component/resource"
	C "github.com/metacubex/mihomo/constant"
)

const lfProbeURL = "https://probe.fixture/delay"

type lfProbeLeaf struct {
	C.Proxy
	first string
	calls atomic.Int32
}

func (p *lfProbeLeaf) Name() string        { return "fixture" }
func (p *lfProbeLeaf) Type() C.AdapterType { return C.Socks5 }
func (p *lfProbeLeaf) AliveForTestUrl(string) bool {
	return p.first != "status" || p.calls.Load() > 1
}
func (p *lfProbeLeaf) LastDelayForTestUrl(string) uint16 { return 12 }
func (p *lfProbeLeaf) URLTest(ctx context.Context, _ string, _ utils.IntRanges[uint16]) (uint16, error) {
	if p.calls.Add(1) == 1 {
		switch p.first {
		case "error":
			return 0, fmt.Errorf("probe failed")
		case "zero":
			return 0, nil
		case "wait":
			<-ctx.Done()
			return 0, ctx.Err()
		}
	}
	return 12, nil
}

func lfProbePolicy(t *testing.T) {
	t.Helper()
	if err := lfguard.Configure(map[string]any{
		"prefixes": []string{"10.0.0.0/8"}, "delay-test-url": lfProbeURL,
	}); err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { _ = lfguard.Configure(nil) })
}

func lfProbePair(t *testing.T, leaves ...C.Proxy) []*CompatibleProvider {
	t.Helper()
	var groups []*CompatibleProvider
	for _, name := range []string{"fast", "backup"} {
		nodes := append([]C.Proxy(nil), leaves...)
		hc := NewHealthCheck(nodes, lfProbeURL, 5000, 300, true, nil)
		group, err := NewCompatibleProvider(name, nodes, hc)
		if err != nil {
			t.Fatal(err)
		}
		t.Cleanup(func() { _ = group.Close() })
		groups = append(groups, group)
	}
	return groups
}

func TestLFManagedStartupSharesOnlySuccessWithinOneParse(t *testing.T) {
	lfProbePolicy(t)
	ok, failed := &lfProbeLeaf{}, &lfProbeLeaf{first: "error"}
	zero, rejected := &lfProbeLeaf{first: "zero"}, &lfProbeLeaf{first: "status"}
	nodes := []C.Proxy{ok, failed, zero, rejected}
	groups := lfProbePair(t, nodes...)
	PlanStartupChecks(groups)
	for _, group := range groups {
		group.healthCheck.lfInitialCheck()
	}
	if ok.calls.Load() != 1 || failed.calls.Load() != 2 || zero.calls.Load() != 2 || rejected.calls.Load() != 2 {
		t.Fatal("the second group must retry exactly the unsuccessful leaves")
	}
	// Reuse even the same pointers to catch any process-wide success cache.
	next := lfProbePair(t, nodes...)
	PlanStartupChecks(next)
	for _, group := range next {
		group.healthCheck.lfInitialCheck()
	}
	if ok.calls.Load() != 2 || failed.calls.Load() != 3 || zero.calls.Load() != 3 || rejected.calls.Load() != 3 {
		t.Fatal("a new configuration inherited a previous observation")
	}
}

func TestLFManagedStartupRequiresIdenticalProbes(t *testing.T) {
	lfProbePolicy(t)
	for name, change := range map[string]func(*HealthCheck){
		"target":                     func(h *HealthCheck) { h.url += "/other" },
		"timeout":                    func(h *HealthCheck) { h.timeout /= 2 },
		"status":                     func(h *HealthCheck) { h.expectedStatus, _ = utils.NewUnsignedRanges[uint16]("204") },
		"same name different object": func(h *HealthCheck) { h.proxies[1] = &lfProbeLeaf{} },
		"order":                      func(h *HealthCheck) { h.proxies[1], h.proxies[2] = h.proxies[2], h.proxies[1] },
		"disabled":                   func(h *HealthCheck) { h.interval = 0 },
		"extra task":                 func(h *HealthCheck) { h.extra["extra"] = &extraOption{} },
	} {
		t.Run(name, func(t *testing.T) {
			groups := lfProbePair(t, &lfProbeLeaf{}, &lfProbeLeaf{}, &lfProbeLeaf{})
			change(groups[1].healthCheck)
			PlanStartupChecks(groups)
			if groups[0].healthCheck.lfStartup != nil || groups[1].healthCheck.lfStartup != nil {
				t.Fatal("different startup probes shared a result")
			}
		})
	}
}

func TestLFManagedStartupReloadCancelsOwnerAndWaiter(t *testing.T) {
	synctest.Test(t, func(t *testing.T) {
		lfProbePolicy(t)
		leaf := &lfProbeLeaf{first: "wait"}
		groups := lfProbePair(t, leaf)
		PlanStartupChecks(groups)
		var finished atomic.Int32
		for _, group := range groups {
			go func(hc *HealthCheck) {
				hc.lfInitialCheck()
				finished.Add(1)
			}(group.healthCheck)
		}
		synctest.Wait()
		if leaf.calls.Load() != 1 || finished.Load() != 0 {
			t.Fatal("duplicate dial while a probe was pending")
		}
		lfProbePolicy(t)
		synctest.Wait()
		if leaf.calls.Load() != 1 || finished.Load() != 2 {
			t.Fatal("old checks continued or retried after policy replacement")
		}
	})
}

func lfProviderPayload(name string, insecure bool) []byte {
	return []byte(fmt.Sprintf("proxies:\n  - {name: %s, type: socks5, server: 127.0.0.1, port: 1080, skip-cert-verify: %t}\n", name, insecure))
}

func lfProviderFixture(t *testing.T, cached, remote []byte, fallback bool) (*ProxySetProvider, string, *atomic.Value) {
	t.Helper()
	if err := lfguard.Configure(map[string]any{"prefixes": []string{"10.0.0.0/8"}}); err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { _ = lfguard.Configure(nil) })
	body := new(atomic.Value)
	body.Store(remote)
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		_, _ = w.Write(body.Load().([]byte))
	}))
	t.Cleanup(server.Close)
	path := filepath.Join(t.TempDir(), "provider.yaml")
	if err := os.WriteFile(path, cached, 0600); err != nil {
		t.Fatal(err)
	}
	parser, err := NewProxiesParser("fixture", nil, "", "", "", "", overrideSchema{}, "")
	if err != nil {
		t.Fatal(err)
	}
	var payload []map[string]any
	if fallback {
		payload = []map[string]any{{"name": "fallback", "type": "socks5", "server": "127.0.0.1", "port": 1080}}
	}
	vehicle := resource.NewHTTPVehicle(server.URL, path, "", nil, 2*time.Second, 1<<20)
	provider, err := NewProxySetProvider("fixture", 0, payload, parser, vehicle, NewHealthCheck(nil, "", 0, 0, true, nil))
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { _ = provider.Close() })
	return provider, path, body
}

func TestLFManagedProviderRefreshPreservesLastValidNodesAndCache(t *testing.T) {
	safe := lfProviderPayload("safe", false)
	provider, path, body := lfProviderFixture(t, safe, lfProviderPayload("safe", true), false)
	if err := provider.Initial(); err != nil {
		t.Fatal(err)
	}
	if err := provider.Update(); err == nil {
		t.Fatal("insecure refresh accepted")
	}
	cache, _ := os.ReadFile(path)
	if provider.Count() != 1 || provider.Proxies()[0].Name() != "safe" || string(cache) != string(safe) {
		t.Fatal("failed refresh replaced the last valid state")
	}
	body.Store(lfProviderPayload("recovered", false))
	if err := provider.Update(); err != nil {
		t.Fatal(err)
	}
	if provider.Proxies()[0].Name() != "recovered" {
		t.Fatal("corrected source did not recover")
	}
}

func TestLFManagedProviderInheritsGroupScheduleForSameEndpoint(t *testing.T) {
	const target = "https://probe.fixture/delay"
	if err := lfguard.Configure(map[string]any{
		"prefixes": []string{"10.0.0.0/8"}, "delay-test-url": target,
	}); err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { _ = lfguard.Configure(nil) })
	check := NewHealthCheck(nil, target, 5000, 0, true, nil)
	defer check.close()
	check.registerHealthCheckTask(target, nil, "", 300)
	check.registerHealthCheckTask(target, nil, "", 600)
	if check.interval != 300*time.Second || len(check.extra) != 0 {
		t.Fatalf("same endpoint should inherit one schedule: interval %s, %d extra tests", check.interval, len(check.extra))
	}
}

func TestLFManagedProviderInvalidCacheFallsBackToRemote(t *testing.T) {
	safe := lfProviderPayload("remote", false)
	provider, path, _ := lfProviderFixture(t, lfProviderPayload("old-unsafe", true), safe, false)
	if err := provider.Initial(); err != nil {
		t.Fatal(err)
	}
	cache, _ := os.ReadFile(path)
	if provider.Count() != 1 || provider.Proxies()[0].Name() != "remote" || string(cache) != string(safe) {
		t.Fatal("valid remote did not replace rejected cold cache")
	}
}

func TestLFManagedProviderFailedInitialRetainsConfiguredFallback(t *testing.T) {
	for _, fallback := range []bool{false, true} {
		t.Run(fmt.Sprint(fallback), func(t *testing.T) {
			bad := lfProviderPayload("unsafe", true)
			provider, _, body := lfProviderFixture(t, bad, bad, fallback)
			if err := provider.Initial(); err == nil {
				t.Fatal("insecure initial accepted")
			}
			want := 0
			if fallback {
				want = 1
			}
			if provider.Count() != want {
				t.Fatalf("count = %d, want %d", provider.Count(), want)
			}
			body.Store(lfProviderPayload("recovered", false))
			if err := provider.Update(); err != nil {
				t.Fatal(err)
			}
			if provider.Count() != 1 {
				t.Fatal("provider did not recover after source correction")
			}
		})
	}
}
