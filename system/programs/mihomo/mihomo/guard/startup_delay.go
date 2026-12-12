package provider

import (
	"context"
	"time"

	"github.com/metacubex/mihomo/component/lfguard"
	C "github.com/metacubex/mihomo/constant"
	"golang.org/x/exp/slices"
	"golang.org/x/sync/errgroup"
)

type lfStartupRound struct {
	policy context.Context
	// Each position has one cancellable turn. Its value records whether the
	// shared proxy has already published a successful sample for this round.
	turns []chan bool
}

// PlanStartupChecks runs before any provider starts. The local map never
// survives a config parse. Intervals and lazy scheduling remain per group.
func PlanStartupChecks(groups []*CompatibleProvider) {
	policy, target := lfguard.StartupDelayPolicy()
	if policy == nil || len(groups) < 2 {
		return
	}
	type key struct {
		timeout time.Duration
		status  string
		count   int
		first   C.Proxy
	}
	plans := make(map[key][]*HealthCheck)
	for _, group := range groups {
		hc := group.healthCheck
		if !hc.auto() || hc.url != target || len(hc.extra) != 0 || !lfStaticLeaves(hc.proxies) {
			continue
		}
		k := key{hc.timeout, hc.expectedStatus.String(), len(hc.proxies), hc.proxies[0]}
		for _, other := range plans[k] {
			// Both groups must read the very same proxy objects in order.
			// Names or endpoint strings alone cannot identify credentials.
			if !slices.Equal(hc.proxies, other.proxies) || !slices.Equal(hc.expectedStatus, other.expectedStatus) {
				continue
			}
			if other.lfStartup == nil {
				round := &lfStartupRound{policy: policy, turns: make([]chan bool, k.count)}
				for i := range round.turns {
					round.turns[i] = make(chan bool, 1)
					round.turns[i] <- false
				}
				other.lfStartup = round
			}
			hc.lfStartup = other.lfStartup
			break
		}
		if hc.lfStartup == nil {
			plans[k] = append(plans[k], hc)
		}
	}
}

func lfStaticLeaves(proxies []C.Proxy) bool {
	for _, proxy := range proxies {
		switch proxy.Type() {
		case C.Direct, C.Reject, C.RejectDrop, C.Compatible, C.Pass, C.PassRule, C.Rematch, C.Dns,
			C.Relay, C.Selector, C.Fallback, C.URLTest, C.LoadBalance:
			return false
		}
	}
	return len(proxies) != 0
}

func (hc *HealthCheck) lfInitialCheck() {
	hc.mu.Lock()
	round := hc.lfStartup
	hc.lfStartup = nil
	hc.mu.Unlock()
	if round == nil {
		hc.check()
		return
	}

	// Preserve the provider's existing exclusion with on-failure checks.
	_, _, _ = hc.singleDo.Do(func() (struct{}, error) {
		ctx, cancel := context.WithCancel(round.policy)
		stop := context.AfterFunc(hc.ctx, cancel)
		defer stop()
		defer cancel()
		var workers errgroup.Group
		workers.SetLimit(lfguard.BackgroundDelayConcurrency)
		for index, proxy := range hc.proxies {
			if ctx.Err() != nil || hc.ctx.Err() != nil {
				break
			}
			turn, proxy := round.turns[index], proxy
			workers.Go(func() error {
				select {
				case <-ctx.Done():
					return nil
				case success := <-turn:
					if !success && ctx.Err() == nil && hc.ctx.Err() == nil {
						probe, finish := lfguard.ScheduledDelay(ctx, hc.timeout)
						delay, err := proxy.URLTest(probe, hc.url, hc.expectedStatus)
						success = err == nil && delay > 0 && probe.Err() == nil && proxy.AliveForTestUrl(hc.url)
						finish()
					}
					turn <- success
					return nil
				}
			})
		}
		_ = workers.Wait()
		return struct{}{}, nil
	})
}
