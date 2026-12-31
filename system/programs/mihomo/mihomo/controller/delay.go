package route

import (
	"context"
	"net"
	"net/url"
	"strconv"
	"sync"
	"time"

	"github.com/metacubex/chi/render"
	"github.com/metacubex/http"
	"github.com/metacubex/mihomo/adapter/outboundgroup"
	"github.com/metacubex/mihomo/component/lfguard"
	C "github.com/metacubex/mihomo/constant"
	"github.com/metacubex/mihomo/tunnel"
	"golang.org/x/sys/unix"
)

type lfControllerRoot struct{}

// The GUI Unix relay connects as the desktop user. Only a direct root peer
// can request the separate health targets, regardless of request headers.
func lfControllerPeer(ctx context.Context, conn net.Conn) context.Context {
	socket, ok := conn.(*net.UnixConn)
	if !ok {
		return ctx
	}
	raw, err := socket.SyscallConn()
	if err != nil {
		return ctx
	}
	root := false
	err = raw.Control(func(fd uintptr) {
		cred, err := unix.GetsockoptUcred(int(fd), unix.SOL_SOCKET, unix.SO_PEERCRED)
		root = err == nil && cred.Uid == 0
	})
	if err == nil && root {
		return context.WithValue(ctx, lfControllerRoot{}, true)
	}
	return ctx
}

var (
	lfDelayRequests = make(chan struct{}, 256)
	lfDelayBatches  = struct {
		sync.Mutex
		active map[string]bool
	}{active: make(map[string]bool)}
)

func lfReserveDelay(batch string) func() {
	if batch == "" {
		select {
		case lfDelayRequests <- struct{}{}:
			return func() { <-lfDelayRequests }
		default:
			return nil
		}
	}
	lfDelayBatches.Lock()
	defer lfDelayBatches.Unlock()
	if lfDelayBatches.active[batch] || len(lfDelayBatches.active) >= 4 {
		return nil
	}
	lfDelayBatches.active[batch] = true
	return func() {
		lfDelayBatches.Lock()
		delete(lfDelayBatches.active, batch)
		lfDelayBatches.Unlock()
	}
}

type lfDelayCall struct {
	ctx    context.Context
	stop   func()
	target string
	query  url.Values
}

func lfRefuseRevoked(w http.ResponseWriter, r *http.Request, ctx context.Context) bool {
	if context.Cause(ctx) != lfguard.ErrDesktopRevoked {
		return false
	}
	lfRefuseDelay(w, r, http.StatusForbidden, lfguard.ErrDesktopRevoked.Error())
	return true
}

func lfSessionCheck(w http.ResponseWriter, r *http.Request) {
	root, _ := r.Context().Value(lfControllerRoot{}).(bool)
	if !root || len(r.URL.RawQuery) > 4096 {
		lfRefuseDelay(w, r, http.StatusForbidden, "session check is not authorized")
		return
	}
	query, err := url.ParseQuery(r.URL.RawQuery)
	if err != nil || len(query) != 1 || len(query["url"]) != 1 {
		lfRefuseDelay(w, r, http.StatusForbidden, "session check is not authorized")
		return
	}
	target := query.Get("url")
	ctx, allowed := lfguard.WithSessionCheck(r.Context(), target)
	if !allowed {
		lfRefuseDelay(w, r, http.StatusForbidden, "session check is not authorized")
		return
	}
	proxy := r.Context().Value(CtxKeyProxy).(C.Proxy)
	switch proxy.Type() {
	case C.Shadowsocks, C.Socks5, C.Http, C.Vmess, C.Vless, C.Trojan, C.Hysteria2, C.Tuic, C.AnyTLS:
	default:
		lfRefuseDelay(w, r, http.StatusForbidden, "session check requires a remote leaf")
		return
	}
	ctx, cancel := context.WithTimeout(ctx, lfguard.HealthSessionTimeout)
	defer cancel()
	_, err = proxy.URLTest(ctx, target, nil)
	reason := lfguard.SessionFailure(ctx, err)
	session := "session-unavailable"
	switch reason {
	case "":
		session, reason = "ok", "ok"
	case "node-auth":
		session = reason
	}
	render.JSON(w, r, render.M{"session": session, "reason": reason})
}

// Intersect the requested selector with the actual remote leaf objects.
// Never delegate a recovery request to a group, DIRECT, or an ECH lookup.
func lfRecoveryLeaves(proxy C.Proxy, remote C.Proxy) ([]C.Proxy, bool) {
	if remote == nil {
		return nil, false
	}
	approved, ok := remote.Adapter().(*outboundgroup.Selector)
	if !ok {
		return nil, false
	}
	allowed := make(map[string]C.Proxy)
	for _, leaf := range approved.Proxies() {
		switch leaf.Type() {
		case C.Shadowsocks, C.Socks5, C.Http, C.Vmess, C.Vless, C.Trojan, C.Hysteria2, C.Tuic, C.AnyTLS:
			allowed[leaf.Name()] = leaf
		}
	}
	if allowed[proxy.Name()] == proxy {
		return []C.Proxy{proxy}, false
	}
	group, ok := proxy.Adapter().(*outboundgroup.Selector)
	if !ok {
		return nil, false
	}
	var leaves []C.Proxy
	for _, member := range group.Proxies() {
		if allowed[member.Name()] == member {
			leaves = append(leaves, member)
			delete(allowed, member.Name())
		}
	}
	return leaves, true
}

func lfRecoveryDelay(w http.ResponseWriter, r *http.Request) {
	if r.URL.RawQuery != "" || !lfguard.ManagedDelay() || lfguard.SingleEgress() {
		lfRefuseDelay(w, r, http.StatusForbidden, "recovery test not authorized")
		return
	}
	ctx, stop, ok := recoveryController.begin(r.Context())
	if !ok {
		lfRefuseDelay(w, r, http.StatusForbidden, "verified blocked rules policy required")
		return
	}
	defer stop()
	proxy := ctx.Value(CtxKeyProxy).(C.Proxy)
	leaves, batch := lfRecoveryLeaves(proxy, tunnel.Proxies()["lf-remote"])
	if _, target := lfguard.RecoverySession(ctx, 0); len(leaves) == 0 || target == "" {
		lfRefuseDelay(w, r, http.StatusForbidden, "remote recovery leaves required")
		return
	}
	key := ""
	timeout := lfguard.SingleSessionTimeout
	if batch {
		key = "recovery"
		timeout = lfguard.BatchSessionTimeout
	}
	release := lfReserveDelay(key)
	if release == nil {
		lfRefuseDelay(w, r, http.StatusTooManyRequests, "recovery tests are busy")
		return
	}
	defer release()
	round, cancel := context.WithTimeout(ctx, 35*time.Second)
	defer cancel()
	var workers sync.WaitGroup
	results := make(map[string]lfguard.HopSession, len(leaves))
	work := make(chan C.Proxy, len(leaves))
	for _, leaf := range leaves {
		results[leaf.Name()] = lfguard.HopSession{Reason: "budget"}
		work <- leaf
	}
	close(work)
	// One recovery batch leaves eight slots for individual requests.
	var lock sync.Mutex
	for i := 0; i < 24 && i < len(leaves); i++ {
		workers.Add(1)
		go func() {
			defer workers.Done()
			for leaf := range work {
				// Do not report a slow node when the queue used up the
				// remaining round before both endpoints could be tried.
				if deadline, _ := round.Deadline(); time.Until(deadline) < 2*timeout || round.Err() != nil {
					return
				}
				sample := lfguard.MeasureRecoverySession(round, leaf, timeout)
				lock.Lock()
				results[leaf.Name()] = sample
				lock.Unlock()
			}
		}()
	}
	workers.Wait()
	if ctx.Err() != nil {
		lfRefuseDelay(w, r, http.StatusForbidden, "recovery authorization expired")
		return
	}
	if !batch {
		render.JSON(w, r, results[proxy.Name()])
		return
	}
	render.JSON(w, r, results)
}

func lfRefuseDelay(w http.ResponseWriter, r *http.Request, status int, message string) *lfDelayCall {
	render.Status(r, status)
	render.JSON(w, r, newError(message))
	return nil
}

// Pass only the authorized target and time budget to Mihomo's delay handlers.
// A group needs time for the worker queue in addition to each probe's timeout.
func lfDelayHandler(next http.HandlerFunc, group bool) http.HandlerFunc {
	return lfDesktopRequest(func(w http.ResponseWriter, r *http.Request) {
		if !lfguard.Managed() {
			next(w, r)
			return
		}
		name := ""
		if group {
			name = r.Context().Value(CtxKeyProxy).(C.Proxy).Name()
		}
		call := lfStartDelay(w, r, name)
		if call == nil {
			return
		}
		defer call.stop()
		if group {
			call.query.Set("keep-fixed", "true")
		}
		call.query.Set("url", call.target)
		deadline, _ := call.ctx.Deadline()
		// Round up for the wire format. The parent context enforces the exact deadline.
		call.query.Set("timeout", strconv.FormatInt(time.Until(deadline).Milliseconds()+1, 10))
		req := r.Clone(call.ctx)
		req.URL.RawQuery = call.query.Encode()
		next(w, req)
	}, false)
}

func lfStartDelay(w http.ResponseWriter, r *http.Request, group string) *lfDelayCall {
	if lfguard.Chain() {
		return lfRefuseDelay(w, r, http.StatusForbidden, "chain is pinned")
	}
	managed := lfguard.ManagedDelay()
	if managed && len(r.URL.RawQuery) > 4096 {
		return lfRefuseDelay(w, r, http.StatusBadRequest, "invalid delay test parameters")
	}
	query, queryErr := url.ParseQuery(r.URL.RawQuery)
	limit := 16
	if group != "" || managed {
		limit = 32
	}
	timeout, timeoutErr := strconv.ParseInt(query.Get("timeout"), 10, limit)
	if queryErr != nil || timeoutErr != nil {
		return lfRefuseDelay(w, r, http.StatusBadRequest, "invalid delay test parameters")
	}
	ctx := r.Context()
	deadline := context.WithTimeout
	target := query.Get("url")
	release := func() {}
	if managed {
		if timeout <= 0 || len(query["url"]) != 1 || len(query["timeout"]) != 1 ||
			len(query["expected"]) > 1 || query.Get("expected") != "" {
			return lfRefuseDelay(w, r, http.StatusBadRequest, "invalid managed delay test parameters")
		}
		query = url.Values{}
		root, _ := ctx.Value(lfControllerRoot{}).(bool)
		health := root && group == "lf-remote" && timeout <= 1200
		// Verge uses this built-in URL when its writable preference is absent.
		// Translate the request locally and dial only the managed endpoint.
		if !health && (target == "" || target == "http://cp.cloudflare.com/generate_204") {
			target = lfguard.DelayTarget()
		}
		if !lfguard.DelayAllowed(target, health) {
			return lfRefuseDelay(w, r, http.StatusForbidden, "managed delay test endpoint is not authorized")
		}
		if health {
			ctx = lfguard.WithHealthDelay(ctx)
		} else {
			batch := ""
			if group != "" {
				batch = "group/" + group
				deadline = lfguard.ScheduledDelay
			}
			release = lfReserveDelay(batch)
			if release == nil {
				return lfRefuseDelay(w, r, http.StatusTooManyRequests, "managed delay tests are busy")
			}
			ctx, target = lfguard.InteractiveTarget(ctx)
			if timeout > lfguard.MaxInteractiveDelay.Milliseconds() {
				timeout = lfguard.MaxInteractiveDelay.Milliseconds()
			}
		}
	}
	ctx, cancel := deadline(ctx, time.Duration(timeout)*time.Millisecond)
	return &lfDelayCall{ctx: ctx, stop: func() { cancel(); release() }, target: target, query: query}
}

func lfProviderDelay(w http.ResponseWriter, r *http.Request, name string) *lfDelayCall {
	if r.URL.RawQuery != "" {
		return lfRefuseDelay(w, r, http.StatusBadRequest, "managed provider tests use the configured endpoint")
	}
	release := lfReserveDelay("provider/" + name)
	if release == nil {
		return lfRefuseDelay(w, r, http.StatusTooManyRequests, "managed delay tests are busy")
	}
	ctx, target := lfguard.InteractiveTarget(r.Context())
	ctx, cancel := lfguard.ScheduledDelay(ctx, lfguard.MaxInteractiveDelay)
	return &lfDelayCall{
		ctx: ctx, stop: func() { cancel(); release() }, target: target,
	}
}
