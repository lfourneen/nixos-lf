package lfguard

import (
	"bytes"
	"context"
	"crypto/rand"
	"crypto/tls"
	"errors"
	"io"
	"net"
	"net/http"
	"net/http/httptrace"
	"net/netip"
	"net/url"
	"strconv"
	"sync/atomic"
	"syscall"
	"time"

	C "github.com/metacubex/mihomo/constant"
	D "github.com/miekg/dns"
)

const speedHost = "speed.cloudflare.com"

// The isolated measurement helpers have no DNS socket. Resolve the one
// configured service through the managed validator before entering either hop.
func ResolveHopPeer(ctx context.Context, web bool) (netip.Addr, error) {
	p := current.Load()
	if p == nil || !p.Chain || !p.RequireProtectedTransport {
		return netip.Addr{}, errors.New("missing chain policy")
	}
	host := speedHost
	if web {
		if !validDelayURL(p.DelayTestURL, true) {
			return netip.Addr{}, errors.New("missing HTTPS test site")
		}
		u, _ := url.Parse(p.DelayTestURL)
		host = u.Hostname()
	}
	ips, err := validatedIPs(ctx, host)
	if err != nil || len(ips) == 0 {
		return netip.Addr{}, errors.New("test site unavailable")
	}
	peer := ips[0].Unmap()
	for _, ip := range ips {
		ip = ip.Unmap()
		if p.unsafe(ip) || p.blocked(ip) {
			return netip.Addr{}, errors.New("invalid test site address")
		}
		if !peer.Is4() && ip.Is4() {
			peer = ip
		}
	}
	return peer, nil
}

// Keep the normal certificate, Host header and byte limits. Only the
// coordinator supplies the validated numeric destination on the private pipe.
func MeasureHopSpeed(ctx context.Context, proxy C.Proxy, direction string, peer netip.Addr) SpeedResult {
	p := current.Load()
	if p == nil || !p.Chain || !p.RequireProtectedTransport || !peer.IsValid() || p.unsafe(peer) || p.blocked(peer) {
		return SpeedResult{Status: "failed"}
	}
	return measureAt(ctx, proxy, direction, "batch", peer)
}

func measureAt(ctx context.Context, proxy C.Proxy, direction, sample string, peer netip.Addr) SpeedResult {
	return speedTransfer(ctx, direction, sample, nil, func(ctx context.Context) (net.Conn, error) {
		return proxy.DialContext(ctx, &C.Metadata{
			NetWork: C.TCP, Type: C.INNER, DstIP: peer, DstPort: 443, LFRuleDNS: true, LFDelay: true,
		})
	})
}

// A blocked route can have a dead DNS upstream. Resolve just the built-in
// speed service over authenticated DoH on the tested leaf. Never expose a
// resolver to the desktop or consult the system resolver on failure.
func MeasureRecoverySpeed(ctx context.Context, proxy C.Proxy, direction, sample string) SpeedResult {
	p := current.Load()
	if p == nil || !p.RequireProtectedTransport || !ManagedDelay() {
		return SpeedResult{Status: "failed"}
	}
	for i, target := range p.sessionTargets {
		if i >= 2 || ctx.Err() != nil {
			break
		}
		check, ok := WithSessionCheck(ctx, target)
		if !ok {
			continue
		}
		attempt, stop := context.WithTimeout(check, 2500*time.Millisecond)
		peer := recoverySpeedAddress(attempt, p, proxy, target)
		stop()
		if peer.IsValid() {
			return measureAt(ctx, proxy, direction, sample, peer)
		}
	}
	return SpeedResult{Status: "failed", Reason: "connect"}
}

func recoverySpeedAddress(ctx context.Context, p *policy, proxy C.Proxy, target string) netip.Addr {
	var none netip.Addr
	u, err := url.Parse(target)
	if err != nil || !SessionCheck(ctx, target) {
		return none
	}
	ip, err := netip.ParseAddr(u.Hostname())
	if err != nil || p.unsafe(ip) || p.blocked(ip) {
		return none
	}
	port := u.Port()
	if port == "" {
		port = "443"
	}
	endpoint, err := netip.ParseAddrPort(net.JoinHostPort(ip.String(), port))
	if err != nil || endpoint.Port() == 0 {
		return none
	}
	transport := &http.Transport{DisableKeepAlives: true, DisableCompression: true, MaxResponseHeaderBytes: 16384,
		DialContext: func(_ context.Context, _, address string) (net.Conn, error) {
			if address != net.JoinHostPort(u.Hostname(), port) || ctx.Err() != nil {
				return nil, errors.New("invalid recovery resolver")
			}
			return proxy.DialContext(ctx, &C.Metadata{NetWork: C.TCP, Type: C.INNER, DstIP: ip, DstPort: endpoint.Port(), LFRuleDNS: true, LFDelay: true})
		}}
	defer transport.CloseIdleConnections()
	query := new(D.Msg)
	query.SetQuestion(D.Fqdn(speedHost), D.TypeA)
	wire, err := query.Pack()
	if err != nil {
		return none
	}
	req, err := http.NewRequestWithContext(ctx, http.MethodPost, target, bytes.NewReader(wire))
	if err != nil {
		return none
	}
	req.Header.Set("Content-Type", "application/dns-message")
	req.Header.Set("Accept", "application/dns-message")
	resp, err := transport.RoundTrip(req)
	if err != nil {
		return none
	}
	defer resp.Body.Close()
	if resp.StatusCode != http.StatusOK || resp.Header.Get("Content-Type") != "application/dns-message" {
		return none
	}
	body, err := io.ReadAll(io.LimitReader(resp.Body, 65536))
	var answer D.Msg
	if err != nil || len(body) > 65535 || answer.Unpack(body) != nil || !answer.Response || answer.Truncated ||
		answer.Id != query.Id || answer.Rcode != D.RcodeSuccess || len(answer.Question) != 1 || answer.Question[0] != query.Question[0] {
		return none
	}
	var peer netip.Addr
	for _, rr := range answer.Answer {
		a, ok := rr.(*D.A)
		if !ok || a.Hdr.Name != query.Question[0].Name || a.Hdr.Class != D.ClassINET {
			continue
		}
		addr, ok := netip.AddrFromSlice(a.A)
		addr = addr.Unmap()
		if !ok || !addr.Is4() || p.unsafe(addr) || p.blocked(addr) {
			return none
		}
		if !peer.IsValid() {
			peer = addr
		}
	}
	return peer
}

type SpeedResult struct {
	Status    string  `json:"status"`
	Reason    string  `json:"reason,omitempty"`
	Bytes     int64   `json:"bytes,omitempty"`
	SetupMS   float64 `json:"setup_ms,omitempty"`
	ElapsedMS float64 `json:"elapsed_ms,omitempty"`
}

// A transfer never goes through the URLTest path, selector or delay history.
func MeasureSpeed(ctx context.Context, proxy C.Proxy, direction, sample string) SpeedResult {
	switch proxy.Type() {
	case C.Shadowsocks, C.Socks5, C.Http, C.Vmess, C.Vless, C.Trojan, C.Hysteria2, C.Tuic, C.AnyTLS:
	default:
		return SpeedResult{Status: "failed", Reason: "unsupported"}
	}
	return speedTransfer(ctx, direction, sample, nil, func(ctx context.Context) (net.Conn, error) {
		// Apply the managed resolver and reject private answers even for this internal request.
		return proxy.DialContext(ctx, &C.Metadata{
			NetWork: C.TCP, Type: C.INNER, Host: speedHost, DstPort: 443, LFRuleDNS: true, LFDelay: true,
		})
	})
}

func speedTransfer(parent context.Context, direction, sample string, config *tls.Config,
	dial func(context.Context) (net.Conn, error)) SpeedResult {
	size := map[string]int64{"single": 4 << 20, "batch": 1 << 20}[sample]
	if size == 0 || (direction != "download" && direction != "upload") {
		return SpeedResult{Status: "failed"}
	}
	if direction == "upload" {
		size /= 2
	}
	budget := 20 * time.Second
	if sample == "batch" {
		budget = 6 * time.Second
	}
	ctx, cancel := context.WithTimeout(parent, budget)
	defer cancel()
	// Keep the connection private to one direction on one leaf. No environment
	// proxy, browser cookies, redirects or cross-node idle connection pool.
	transport := &http.Transport{
		TLSClientConfig: config, DisableCompression: true, TLSHandshakeTimeout: 6 * time.Second,
		MaxResponseHeaderBytes: 32 << 10,
		DialContext: func(_ context.Context, network, address string) (net.Conn, error) {
			if address != speedHost+":443" || ctx.Err() != nil {
				return nil, errors.New("invalid speed test destination")
			}
			connect, stop := context.WithTimeout(ctx, 6*time.Second)
			defer stop()
			return dial(connect)
		},
	}
	defer transport.CloseIdleConnections()
	if sample == "batch" {
		return speedRequest(ctx, transport, direction, size)
	}

	// A slow path can finish a small, verifiable sample even if it could
	// never deliver the full payload within the direction's deadline.
	first := speedRequest(ctx, transport, direction, size/16)
	if ctx.Err() == context.Canceled {
		return SpeedResult{Status: "cancelled"}
	}
	if first.Status != "ok" {
		return first
	}
	deadline, _ := ctx.Deadline()
	if first.ElapsedMS*15 >= float64(time.Until(deadline))/1e6 {
		first.Reason = "budget"
		return first
	}
	rest := speedRequest(ctx, transport, direction, size-first.Bytes)
	if ctx.Err() == context.Canceled || rest.Status == "cancelled" {
		return SpeedResult{Status: "cancelled"}
	}
	if rest.Status == "timeout" {
		first.Reason = "timeout"
		return first
	}
	if rest.Reason == "interrupted" {
		first.Reason = "interrupted"
		return first
	}
	if rest.Status != "ok" {
		return rest
	}
	first.Bytes += rest.Bytes
	first.SetupMS += rest.SetupMS
	first.ElapsedMS += rest.ElapsedMS
	return first
}

func speedRequest(ctx context.Context, transport *http.Transport, direction string, size int64) SpeedResult {
	method, path := http.MethodGet, "/__down?bytes="+strconv.FormatInt(size, 10)
	var body io.Reader
	if direction == "upload" {
		method, path = http.MethodPost, "/__up"
		body = io.LimitReader(rand.Reader, size)
	}
	req, err := http.NewRequestWithContext(ctx, method, "https://"+speedHost+path, body)
	if err != nil {
		return SpeedResult{Status: "failed"}
	}
	if body != nil {
		req.ContentLength = size
		req.Header.Set("Content-Type", "application/octet-stream")
	}
	req.Header.Set("Accept-Encoding", "identity")
	req.Header.Set("Cache-Control", "no-store")
	start := time.Now()
	var connected atomic.Int64
	var handshake atomic.Bool
	written := make(chan error, 1)
	trace := &httptrace.ClientTrace{
		TLSHandshakeStart: func() { handshake.Store(true) },
		GotConn:           func(httptrace.GotConnInfo) { connected.Store(time.Since(start).Nanoseconds()) },
	}
	if body != nil {
		trace.WroteRequest = func(info httptrace.WroteRequestInfo) { written <- info.Err }
	}
	req = req.WithContext(httptrace.WithClientTrace(ctx, trace))
	failure := func(err error) SpeedResult {
		var network net.Error
		switch {
		case errors.Is(ctx.Err(), context.Canceled):
			return SpeedResult{Status: "cancelled"}
		case errors.Is(ctx.Err(), context.DeadlineExceeded) || errors.As(err, &network) && network.Timeout():
			return SpeedResult{Status: "timeout"}
		case connected.Load() > 0:
			return SpeedResult{Status: "failed", Reason: "interrupted"}
		case handshake.Load():
			return SpeedResult{Status: "failed", Reason: "tls"}
		default:
			return SpeedResult{Status: "failed", Reason: "connect"}
		}
	}
	if ctx.Err() != nil {
		return failure(ctx.Err())
	}
	response, err := transport.RoundTrip(req)
	// Only retry a transient setup failure before the first HTTP write.
	if err != nil && ctx.Err() == nil && connected.Load() == 0 && transientSetup(err) {
		handshake.Store(false)
		retry := req.Clone(req.Context())
		if body != nil {
			retry.Body = io.NopCloser(io.LimitReader(rand.Reader, size))
		}
		response, err = transport.RoundTrip(retry)
	}
	if err != nil {
		return failure(err)
	}
	defer response.Body.Close()
	switch {
	case response.StatusCode == http.StatusTooManyRequests:
		return SpeedResult{Status: "failed", Reason: "rate-limit"}
	case response.StatusCode == http.StatusForbidden:
		return SpeedResult{Status: "failed", Reason: "forbidden"}
	case response.StatusCode != http.StatusOK && !(direction == "upload" && response.StatusCode == http.StatusNoContent):
		return SpeedResult{Status: "failed", Reason: "http"}
	}
	if encoding := response.Header.Get("Content-Encoding"); encoding != "" && encoding != "identity" {
		return SpeedResult{Status: "failed", Reason: "invalid"}
	}
	limit := size
	if direction == "upload" {
		limit = 4096
	}
	count, err := io.Copy(io.Discard, io.LimitReader(response.Body, limit+1))
	if err != nil || ctx.Err() != nil {
		return failure(err)
	}
	if count > limit || (direction == "download" && count != size) {
		return SpeedResult{Status: "failed", Reason: "invalid"}
	}
	if direction == "upload" {
		// A response alone cannot prove that the full request was sent.
		select {
		case err = <-written:
			if err != nil {
				return failure(err)
			}
		case <-ctx.Done():
			return failure(ctx.Err())
		}
	}
	setup := time.Duration(connected.Load())
	return SpeedResult{Status: "ok", Bytes: size, SetupMS: float64(setup) / 1e6, ElapsedMS: float64(time.Since(start)-setup) / 1e6}
}

func transientSetup(err error) bool {
	var network net.Error
	return errors.Is(err, io.EOF) || errors.Is(err, io.ErrUnexpectedEOF) || errors.Is(err, syscall.ECONNRESET) ||
		errors.As(err, &network) && network.Timeout()
}
