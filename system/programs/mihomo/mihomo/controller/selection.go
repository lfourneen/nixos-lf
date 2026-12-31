package route

import (
	"context"
	"crypto/rand"
	"encoding/hex"
	"strconv"
	"sync"
	"time"

	"github.com/metacubex/chi/render"
	"github.com/metacubex/http"
	"github.com/metacubex/mihomo/adapter/outboundgroup"
	"github.com/metacubex/mihomo/component/lfguard"
	"github.com/metacubex/mihomo/component/profile/cachefile"
	C "github.com/metacubex/mihomo/constant"
	"github.com/metacubex/mihomo/tunnel"
)

func lfHealthDelay(w http.ResponseWriter, r *http.Request) {
	root, _ := r.Context().Value(lfControllerRoot{}).(bool)
	proxy := r.Context().Value(CtxKeyProxy).(C.Proxy)
	group := tunnel.Proxies()["lf-remote"]
	if !root || group == nil || !lfguard.ManagedDelay() || lfguard.SingleEgress() || len(r.URL.RawQuery) > 4096 {
		lfRefuseDelay(w, r, http.StatusForbidden, "leaf probe not authorized")
		return
	}
	selector, ok := group.Adapter().(*outboundgroup.Selector)
	target := r.URL.Query().Get("url")
	if ok && lfguard.DelayAllowed(target, true) && target != "" {
		for _, leaf := range selector.Proxies() {
			if leaf != proxy {
				continue
			}
			switch leaf.Type() {
			case C.Shadowsocks, C.Socks5, C.Http, C.Vmess, C.Vless, C.Trojan, C.Hysteria2, C.Tuic, C.AnyTLS:
				ctx, cancel := context.WithTimeout(lfguard.WithHealthDelay(r.Context()), lfguard.HealthSessionTimeout)
				defer cancel()
				_, err := leaf.URLTest(ctx, target, nil)
				render.JSON(w, r, render.M{"ok": err == nil})
				return
			}
		}
	}
	lfRefuseDelay(w, r, http.StatusForbidden, "leaf probe not authorized")
}

const selectionTrialTimeout = 7 * time.Second

type exitMatch struct {
	at   time.Time
	exit lfguard.ObservedExit
}

type selectionState struct {
	proxy     C.Proxy
	revision  uint64
	original  string
	timer     *time.Timer
	exit      lfguard.ObservedExit
	exitIssue string
	observed  time.Time
	nextCheck time.Time
	matches   map[string]exitMatch
	trialExit lfguard.ObservedExit
}

var selections = struct {
	sync.Mutex
	boot  string
	next  uint64
	slots map[string]*selectionState
}{slots: make(map[string]*selectionState)}

func (s *selectionState) advance() {
	selections.next++
	s.revision = selections.next
	if s.timer != nil {
		s.timer.Stop()
		s.timer = nil
	}
	s.original = ""
	s.matches = nil
	s.trialExit = lfguard.ObservedExit{}
}

func (s *selectionState) freshExit(now time.Time) bool {
	return s.exit.Complete() && !now.Before(s.observed) && now.Sub(s.observed) < 15*time.Minute
}

// Called with selections locked. Network I/O must never block a manual PUT.
// Observe the healthy selection only. A failed leaf cannot establish a new
// reference via a candidate, even after rollback or expiry.
func (s *selectionState) compareExit(ctx context.Context, selector *outboundgroup.Selector, action, name string) string {
	current := selector.Now()
	now := time.Now().Round(0)
	if s.proxy.Name() == "lf-dns" || s.original != "" {
		return "unavailable"
	}
	if action == "observe" {
		if name != current {
			return "unavailable"
		}
		if now.Before(s.nextCheck) {
			if s.freshExit(now) {
				return s.exit.Status()
			}
			if s.exitIssue != "" {
				return s.exitIssue
			}
			return "unavailable"
		}
		s.nextCheck = now.Add(time.Minute)
	} else if name == current || !s.freshExit(now) {
		if s.exitIssue != "" {
			return s.exitIssue
		}
		return "unobserved"
	}
	leaves, _ := lfRecoveryLeaves(s.proxy, tunnel.Proxies()["lf-remote"])
	allowed := make(map[string]C.Proxy, len(leaves))
	for _, leaf := range leaves {
		allowed[leaf.Name()] = leaf
	}
	if allowed[name] == nil || allowed[current] == nil {
		return "unavailable"
	}
	revision := s.revision
	selections.Unlock()
	exit := func() lfguard.ObservedExit {
		defer selections.Lock()
		return lfguard.ObserveExit(ctx, allowed[name])
	}()
	if revision != s.revision || selector.Now() != current || tunnel.Proxies()[s.proxy.Name()] != s.proxy ||
		!controlledSelector(s.proxy.Name()) || ctx.Err() != nil {
		return "unavailable"
	}
	now = time.Now().Round(0)
	if action == "observe" {
		if !exit.Complete() || s.exit.Complete() && s.exit.Compare(exit) != "matched" {
			// A failed renewal may indicate a rotating pool. Do not let
			// earlier observations authorize a switch after that signal.
			s.observed = time.Time{}
			s.matches = nil
			s.exitIssue = exit.Status()
			if s.exit.Complete() {
				s.exitIssue = s.exit.Compare(exit)
			}
			return s.exitIssue
		}
		s.exitIssue = ""
		s.exit, s.observed, s.nextCheck = exit, now, now.Add(5*time.Minute)
		return exit.Status()
	}
	delete(s.matches, name)
	if !s.freshExit(now) {
		return "unavailable"
	}
	if verdict := s.exit.Compare(exit); verdict != "matched" {
		return verdict
	}
	if s.matches == nil {
		s.matches = make(map[string]exitMatch)
	}
	s.matches[name] = exitMatch{now, exit}
	return "matched"
}

func applicationSelector() string {
	rules := tunnel.Rules()
	if len(rules) == 0 || rules[len(rules)-1].RuleType() != C.MATCH {
		return ""
	}
	name := rules[len(rules)-1].Adapter()
	if name == "lf-remote" || name == "lf-dns" {
		return ""
	}
	group := tunnel.Proxies()[name]
	if group == nil {
		return ""
	}
	if _, ok := group.Adapter().(*outboundgroup.Selector); !ok {
		return ""
	}
	return name
}

func controlledSelector(name string) bool {
	return name == "lf-remote" || name == "lf-dns" || name != "" && name == applicationSelector()
}

// This lock also surrounds ordinary GUI writes, even if the GUI picks the
// same leaf that a probe provisionally selected.
func lfLockSelection(_ C.Proxy) func() {
	// Serialise writes even when a concurrent reload changes the MATCH rule.
	selections.Lock()
	return selections.Unlock
}

func lfChangedSelection(proxy C.Proxy) {
	if state := selections.slots[proxy.Name()]; state != nil {
		state.advance()
		state.exit = lfguard.ObservedExit{}
		state.exitIssue = ""
		state.observed, state.nextCheck = time.Time{}, time.Time{}
	}
}

// Record the exact live choices before a queued reload. An implicit first
// member may have no cache entry, or a stale entry for a removed node.
func retainSelections(choices map[string]string) bool {
	proxies := tunnel.Proxies()
	saved := make(map[string]string)
	for _, name := range []string{"lf-remote", applicationSelector()} {
		for name != "" {
			group := proxies[name]
			if group == nil {
				return false
			}
			selector, ok := group.Adapter().(*outboundgroup.Selector)
			if !ok {
				break
			}
			selected := selector.Now()
			state := selections.slots[name]
			if saved[name] != "" || selected == "" || choices[name] != selected ||
				state != nil && state.original != "" {
				return false
			}
			saved[name] = selected
			name = selected
		}
	}
	cache := cachefile.Cache()
	for group, name := range saved {
		cache.SetSelected(group, name)
	}
	actual := cache.SelectedMap()
	for group, name := range saved {
		if actual[group] != name {
			return false
		}
	}
	return saved["lf-remote"] != ""
}

func lfSelection(w http.ResponseWriter, r *http.Request) {
	root, _ := r.Context().Value(lfControllerRoot{}).(bool)
	proxy := r.Context().Value(CtxKeyProxy).(C.Proxy)
	selector, ok := proxy.Adapter().(*outboundgroup.Selector)
	if !root || !ok || !controlledSelector(proxy.Name()) || lfguard.SingleEgress() {
		lfRefuseDelay(w, r, http.StatusForbidden, "selector operation not authorized")
		return
	}
	var request struct {
		Choices map[string]string `json:"choices"`
		Token   string            `json:"token"`
		Action  string            `json:"action"`
		Name    string            `json:"name"`
	}
	if r.Method != http.MethodGet && render.DecodeJSON(r.Body, &request) != nil {
		lfRefuseDelay(w, r, http.StatusBadRequest, "invalid selector operation")
		return
	}
	selections.Lock()
	defer selections.Unlock()
	if r.Method == http.MethodPut && request.Action == "retain" {
		render.JSON(w, r, render.M{"retained": proxy.Name() == "lf-remote" && retainSelections(request.Choices)})
		return
	}
	if selections.boot == "" {
		var nonce [16]byte
		if _, err := rand.Read(nonce[:]); err != nil {
			lfRefuseDelay(w, r, http.StatusServiceUnavailable, "selector generation unavailable")
			return
		}
		selections.boot = hex.EncodeToString(nonce[:])
	}
	state := selections.slots[proxy.Name()]
	if state == nil || state.proxy != proxy {
		state = &selectionState{proxy: proxy}
		state.advance()
		selections.slots[proxy.Name()] = state
	}
	token := func() string { return selections.boot + ":" + strconv.FormatUint(state.revision, 10) }
	if r.Method == http.MethodGet {
		result := render.M{"now": selector.Now(), "token": token()}
		if proxy.Name() == "lf-remote" {
			result["match"] = applicationSelector()
		}
		render.JSON(w, r, result)
		return
	}
	if request.Token != token() {
		lfRefuseDelay(w, r, http.StatusConflict, "selector changed")
		return
	}
	switch request.Action {
	case "observe", "compare":
		result := state.compareExit(r.Context(), selector, request.Action, request.Name)
		reply := render.M{"exit": result}
		if result == "matched" {
			reply["same_city"] = state.exit.SameCity(state.matches[request.Name].exit)
		}
		render.JSON(w, r, reply)
		return
	case "trial":
		if state.original != "" {
			lfRefuseDelay(w, r, http.StatusConflict, "selector already being tested")
			return
		}
		original := selector.Now()
		match := state.matches[request.Name]
		if proxy.Name() != "lf-dns" {
			now := time.Now().Round(0)
			if !state.freshExit(now) || now.Before(match.at) || now.Sub(match.at) > 5*time.Second ||
				state.exit.Compare(match.exit) != "matched" {
				lfRefuseDelay(w, r, http.StatusForbidden, "matching exit observation required")
				return
			}
		}
		if request.Name == original || selector.Set(request.Name) != nil {
			lfRefuseDelay(w, r, http.StatusBadRequest, "invalid selector candidate")
			return
		}
		state.advance()
		state.original = original
		state.trialExit = match.exit
		revision := state.revision
		state.timer = time.AfterFunc(selectionTrialTimeout, func() {
			selections.Lock()
			defer selections.Unlock()
			if state.revision == revision {
				if tunnel.Proxies()[proxy.Name()] == proxy {
					_ = selector.Set(original)
				}
				state.advance()
			}
		})
	case "commit", "rollback":
		if state.original == "" {
			lfRefuseDelay(w, r, http.StatusConflict, "selector trial ended")
			return
		}
		if request.Action == "rollback" {
			_ = selector.Set(state.original)
		} else {
			// Commit a stronger family requirement without extending the
			// original observation's lifetime. Rollback keeps the original.
			if state.trialExit.Complete() {
				state.exit = state.trialExit
			}
			// As with a normal committed selector update, retain the choice.
			lfSaveSelection(proxy, selector.Now())
		}
		state.advance()
	default:
		lfRefuseDelay(w, r, http.StatusBadRequest, "invalid selector operation")
		return
	}
	render.JSON(w, r, render.M{"now": selector.Now(), "token": token()})
}
