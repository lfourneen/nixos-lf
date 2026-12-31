package lfguard

import (
	"context"
	"crypto/sha256"
	"encoding/json"
	"errors"
	"fmt"
	"net/netip"
	"net/url"
	"os"
	"strconv"
	"strings"
	"sync"
	"time"

	"github.com/metacubex/mihomo/common/utils"
	C "github.com/metacubex/mihomo/constant"
	"github.com/metacubex/mihomo/transport/socks5"
	"github.com/metacubex/tls"
	"golang.org/x/exp/slices"
	"golang.org/x/sys/unix"
	"golang.org/x/time/rate"
)

const BackgroundDelayConcurrency = 10
const interactiveConcurrency = 64
const MaxInteractiveDelay = 10 * time.Second
const HealthSessionTimeout = 2200 * time.Millisecond
const BatchSessionTimeout = 2500 * time.Millisecond
const SingleSessionTimeout = 4500 * time.Millisecond

var ErrDesktopRevoked = errors.New("desktop network requests require active proxy authorization")

var (
	delaySlots       = make(chan struct{}, BackgroundDelayConcurrency)
	healthDelaySlots = make(chan struct{}, BackgroundDelayConcurrency)
	recoverySlots    = make(chan struct{}, 32)
	recoveryRate     = rate.NewLimiter(32, 32)
	delayRate        = rate.NewLimiter(10, 24)
	interactiveSlots = make(chan struct{}, interactiveConcurrency)
	batchSlots       = make(chan struct{}, 48)
	interactiveRate  = rate.NewLimiter(64, 128)
)

type healthDelayKey struct{}
type sessionCheckKey struct{}
type recoveryCheckKey struct{}
type interactiveDelayKey struct{}
type desktopDNSKey struct{}
type interactiveTargetKey struct{}
type probeTimeoutKey struct{}

func WithHealthDelay(ctx context.Context) context.Context {
	return context.WithValue(ctx, healthDelayKey{}, true)
}

func HealthDelay(ctx context.Context) bool { return ctx.Value(healthDelayKey{}) == true }

func WithSessionCheck(ctx context.Context, target string) (context.Context, bool) {
	p := current.Load()
	if p == nil || !ManagedDelay() || !slices.Contains(p.sessionTargets, target) || !validDelayURL(target, true) {
		return ctx, false
	}
	u, _ := url.Parse(target)
	if _, err := netip.ParseAddr(u.Hostname()); err != nil {
		return ctx, false
	}
	return context.WithValue(WithHealthDelay(ctx), sessionCheckKey{}, target), true
}

func SessionCheck(ctx context.Context, target string) bool {
	return target != "" && ctx.Value(sessionCheckKey{}) == target
}

// URLTest uses Mihomo's TLS fork. Keep node authentication distinct from
// failures to verify the endpoint and never return adapter error text.
func SessionFailure(ctx context.Context, err error) string {
	var cert *tls.CertificateVerificationError
	switch {
	case err == nil && ctx.Err() == nil:
		return ""
	case errors.Is(err, socks5.ErrAuth) || err != nil && err.Error() == "HTTP need auth":
		return "node-auth"
	case errors.As(err, &cert):
		return "tls-certificate"
	default:
		return traceFailure(ctx, err)
	}
}

// A literal DoH endpoint works even when the validator has lost its upstream.
// The caller never supplies a URL and the sample never updates URLTest history.
func RecoverySession(ctx context.Context, index int) (context.Context, string) {
	p := current.Load()
	if p == nil || p.ProxyOnly || !p.RequireProtectedTransport || index < 0 || index >= len(p.sessionTargets) {
		return ctx, ""
	}
	target := p.sessionTargets[index]
	check, ok := WithSessionCheck(ctx, target)
	if !ok {
		return ctx, ""
	}
	return context.WithValue(check, recoveryCheckKey{}, true), target
}

func MeasureRecoverySession(ctx context.Context, leaf C.Proxy, timeout time.Duration) HopSession {
	return measureSessions(ctx, leaf, timeout, 2, RecoverySession)
}

func WithInteractiveDelay(ctx context.Context) context.Context {
	return context.WithValue(ctx, interactiveDelayKey{}, true)
}

func WithDesktopDNS(ctx context.Context) context.Context {
	return context.WithValue(ctx, desktopDNSKey{}, true)
}

func DesktopDNS(ctx context.Context) bool { return ctx.Value(desktopDNSKey{}) == true }

func bootSeconds() float64 {
	var ts unix.Timespec
	if unix.ClockGettime(unix.CLOCK_BOOTTIME, &ts) != nil {
		return -1
	}
	return float64(ts.Sec) + float64(ts.Nsec)/1e9
}

var coreStarted = bootSeconds()

type delayGeneration struct {
	Version int64  `json:"policy_version"`
	Routing int64  `json:"routing_epoch"`
	Policy  string `json:"routing_policy_digest"`
	Egress  string `json:"egress_requested"`
	Exit    int64  `json:"egress_epoch"`
}

type delayLease struct {
	delayGeneration
	Until    float64 `json:"until"`
	Observed float64 `json:"monotonic_seconds"`
	Fallback string  `json:"delay_fallback"`
}

// Only the supervisor chooses an alternate. A desktop request still has to
// name the configured primary and pays the ordinary interactive quota.
func InteractiveTarget(ctx context.Context) (context.Context, string) {
	ctx = WithInteractiveDelay(ctx)
	p := current.Load()
	if p == nil || p.DelayTestURL == "" || len(p.HealthTestURLs) < 2 {
		return ctx, DelayTarget()
	}
	data, err := os.ReadFile("/run/proxy-mode/authorization.json")
	var lease delayLease
	if err == nil && json.Unmarshal(data, &lease) == nil && lease.Fallback != "" {
		state, _ := os.ReadFile("/run/proxy-mode/state.json")
		if target := observedFallback(p, lease, state, coreStarted, bootSeconds()); target != "" {
			return context.WithValue(ctx, interactiveTargetKey{}, target), target
		}
	}
	return ctx, p.DelayTestURL
}

func observedFallback(p *policy, lease delayLease, stateData []byte, started, now float64) string {
	var state struct {
		delayGeneration
		Mode      string `json:"mode"`
		Requested string `json:"routing_requested"`
	}
	if json.Unmarshal(stateData, &state) != nil || state.Mode != "proxy" {
		return ""
	}
	if state.Requested == "rules" {
		state.Egress, state.Exit = "", 0
	}
	if state.delayGeneration != lease.delayGeneration ||
		lease.Until <= now || started < 0 || lease.Observed < started || now < lease.Observed || now-lease.Observed > 60 {
		return ""
	}
	for _, target := range p.HealthTestURLs {
		if validDelayURL(target, true) && fmt.Sprintf("%x", sha256.Sum256([]byte(p.DelayTestURL+"\n"+target))) == lease.Fallback {
			return target
		}
	}
	return ""
}

// A queued probe gets its dial budget after acquiring its slot.
func ScheduledDelay(ctx context.Context, timeout time.Duration) (context.Context, context.CancelFunc) {
	if !ManagedDelay() {
		return context.WithTimeout(ctx, timeout)
	}
	ctx = context.WithValue(ctx, probeTimeoutKey{}, timeout)
	return context.WithTimeout(ctx, 30*time.Second+timeout)
}

func validateDelayPolicy(p *policy) error {
	if p.DelayTestURL != "" && !validDelayURL(p.DelayTestURL, true) {
		return fmt.Errorf("managed delay test requires an exact HTTPS URL")
	}
	for _, target := range p.HealthTestURLs {
		if !validDelayURL(target, false) {
			return fmt.Errorf("invalid managed health-test URL")
		}
	}
	return nil
}

func validDelayURL(raw string, httpsOnly bool) bool {
	u, err := url.Parse(raw)
	if err != nil || strings.ContainsAny(raw, "\\# \t\r\n") || u.User != nil || u.Hostname() == "" ||
		(u.Scheme != "https" && (httpsOnly || u.Scheme != "http")) {
		return false
	}
	if u.Port() == "" {
		return !strings.HasSuffix(u.Host, ":")
	}
	port, err := strconv.ParseUint(u.Port(), 10, 16)
	return err == nil && port > 0
}

func ManagedDelay() bool {
	p := current.Load()
	return p != nil && p.DelayTestURL != ""
}

// A policy replacement retires the entire startup round, even for the same URL.
func StartupDelayPolicy() (context.Context, string) {
	if p := current.Load(); p != nil {
		return p.startupDelay, p.DelayTestURL
	}
	return nil, ""
}

func DelayTarget() string {
	if p := current.Load(); p != nil {
		return p.DelayTestURL
	}
	return ""
}

func DelayAllowed(target string, health bool) bool {
	p := current.Load()
	return p == nil || p.DelayTestURL == "" || target == p.DelayTestURL ||
		(health && slices.Contains(p.HealthTestURLs, target))
}

// Cover every actual dial, including background and on-failure provider tests.
// The desktop burst is independent of background checks and root health.
func BeginDelay(ctx context.Context, target string) (context.Context, func(), error) {
	if !ManagedDelay() {
		return ctx, func() {}, nil
	}
	health := HealthDelay(ctx)
	alternate := ctx.Value(interactiveTargetKey{}) == target && DelayAllowed(target, true)
	if !alternate && !SessionCheck(ctx, target) && !DelayAllowed(target, health) {
		return ctx, func() {}, fmt.Errorf("managed delay test endpoint is not authorized")
	}
	interactive, _ := ctx.Value(interactiveDelayKey{}).(bool)
	slots, limiter := delaySlots, delayRate
	if ctx.Value(recoveryCheckKey{}) == true {
		slots, limiter = recoverySlots, recoveryRate
	} else if health {
		slots, limiter = healthDelaySlots, nil
	} else if interactive {
		slots, limiter = interactiveSlots, interactiveRate
	}
	select {
	case slots <- struct{}{}:
	case <-ctx.Done():
		return ctx, func() {}, ctx.Err()
	}
	if limiter != nil {
		if err := limiter.Wait(ctx); err != nil {
			<-slots
			return ctx, func() {}, err
		}
	}
	if err := ctx.Err(); err != nil {
		<-slots
		return ctx, func() {}, err
	}
	timeout, _ := ctx.Value(probeTimeoutKey{}).(time.Duration)
	if timeout <= 0 || timeout > MaxInteractiveDelay {
		timeout = MaxInteractiveDelay
	}
	ctx, cancel := context.WithTimeout(ctx, timeout)
	return ctx, func() { cancel(); <-slots }, nil
}

// TestDelayBatch bounds the workers for both controller batch endpoints.
func TestDelayBatch(ctx context.Context, proxies []C.Proxy, target string, expected utils.IntRanges[uint16]) map[string]uint16 {
	limit := BackgroundDelayConcurrency
	interactive, _ := ctx.Value(interactiveDelayKey{}).(bool)
	if interactive {
		// Share a single budget across groups. Leave at least 16 dial
		// slots for individual requests even with four active batches.
		limit = 32
	}
	slots := make(chan struct{}, limit)
	delays := make(map[string]uint16)
	var workers sync.WaitGroup
	var mutex sync.Mutex
probe:
	for _, proxy := range proxies {
		if ManagedDelay() && (proxy.Type() == C.Direct || proxy.Type() == C.Compatible) {
			continue
		}
		select {
		case slots <- struct{}{}:
		case <-ctx.Done():
			break probe
		}
		proxy := proxy
		workers.Add(1)
		go func() {
			defer workers.Done()
			defer func() { <-slots }()
			if interactive {
				select {
				case batchSlots <- struct{}{}:
					defer func() { <-batchSlots }()
				case <-ctx.Done():
					return
				}
			}
			if delay, err := proxy.URLTest(ctx, target, expected); err == nil {
				mutex.Lock()
				delays[proxy.Name()] = delay
				mutex.Unlock()
			}
		}()
	}
	workers.Wait()
	return delays
}
