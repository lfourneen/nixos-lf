package lfguard

import (
	"context"
	"crypto/rand"
	"crypto/tls"
	"errors"
	"io"
	"net"
	"net/http"
	"net/http/httptrace"
	"net/netip"
	"strconv"
	"sync/atomic"
	"syscall"
	"time"

	C "github.com/metacubex/mihomo/constant"
)

const speedHost = "speed.cloudflare.com"

// The isolated measurement helpers have no DNS socket. Resolve the one
// built-in service through the managed validator before entering either hop.
func SpeedPeer(ctx context.Context) (netip.Addr, error) {
	p := current.Load()
	if p == nil || !p.Chain || !p.RequireProtectedTransport {
		return netip.Addr{}, errors.New("missing chain policy")
	}
	ips, err := validatedIPs(ctx, speedHost)
	if err != nil || len(ips) == 0 {
		return netip.Addr{}, errors.New("speed site unavailable")
	}
	peer := ips[0].Unmap()
	for _, ip := range ips {
		ip = ip.Unmap()
		if p.unsafe(ip) || p.blocked(ip) {
			return netip.Addr{}, errors.New("invalid speed site address")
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
	return speedTransfer(ctx, direction, "batch", nil, func(ctx context.Context) (net.Conn, error) {
		return proxy.DialContext(ctx, &C.Metadata{
			NetWork: C.TCP, Type: C.INNER, DstIP: peer, DstPort: 443, LFRuleDNS: true, LFDelay: true,
		})
	})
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
	ctx, cancel := context.WithTimeout(parent, 20*time.Second)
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
