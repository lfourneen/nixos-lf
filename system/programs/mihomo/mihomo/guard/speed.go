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
	"strconv"
	"time"

	C "github.com/metacubex/mihomo/constant"
)

const speedHost = "speed.cloudflare.com"

type SpeedResult struct {
	Status    string  `json:"status"`
	Bytes     int64   `json:"bytes,omitempty"`
	SetupMS   float64 `json:"setup_ms,omitempty"`
	ElapsedMS float64 `json:"elapsed_ms,omitempty"`
}

// A transfer never goes through the URLTest path, selector or delay history.
func MeasureSpeed(ctx context.Context, proxy C.Proxy, direction, sample string) SpeedResult {
	switch proxy.Type() {
	case C.Shadowsocks, C.Socks5, C.Http, C.Vmess, C.Vless, C.Trojan, C.Hysteria2, C.Tuic, C.AnyTLS:
	default:
		return SpeedResult{Status: "failed"}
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
	failed := SpeedResult{Status: "failed"}
	size := map[string]int64{"single": 4 << 20, "batch": 1 << 20}[sample]
	if size == 0 || (direction != "download" && direction != "upload") {
		return failed
	}
	ctx, cancel := context.WithTimeout(parent, 20*time.Second)
	defer cancel()
	failure := func(err error) SpeedResult {
		var network net.Error
		switch {
		case errors.Is(ctx.Err(), context.DeadlineExceeded) || errors.As(err, &network) && network.Timeout():
			return SpeedResult{Status: "timeout"}
		case ctx.Err() != nil:
			return SpeedResult{Status: "cancelled"}
		}
		return failed
	}
	method, path := http.MethodGet, "/__down?bytes="+strconv.FormatInt(size, 10)
	var body io.Reader
	if direction == "upload" {
		size /= 2
		method, path = http.MethodPost, "/__up"
		body = io.LimitReader(rand.Reader, size)
	}
	connected := make(chan time.Time, 1)
	written := make(chan error, 1)
	trace := &httptrace.ClientTrace{
		GotConn:      func(httptrace.GotConnInfo) { connected <- time.Now() },
		WroteRequest: func(info httptrace.WroteRequestInfo) { written <- info.Err },
	}
	req, err := http.NewRequestWithContext(httptrace.WithClientTrace(ctx, trace), method, "https://"+speedHost+path, body)
	if err != nil || ctx.Err() != nil {
		return failure(err)
	}
	if body != nil {
		req.ContentLength = size
		req.Header.Set("Content-Type", "application/octet-stream")
	}
	req.Header.Set("Accept-Encoding", "identity")
	req.Header.Set("Cache-Control", "no-store")
	// One fresh TLS connection, no environment proxy, redirects or retries.
	transport := &http.Transport{
		TLSClientConfig: config, DisableCompression: true, DisableKeepAlives: true,
		MaxResponseHeaderBytes: 32 << 10,
		DialContext: func(_ context.Context, network, address string) (net.Conn, error) {
			if address != speedHost+":443" || ctx.Err() != nil {
				return nil, errors.New("invalid speed test destination")
			}
			return dial(ctx)
		},
	}
	defer transport.CloseIdleConnections()
	start := time.Now()
	response, err := transport.RoundTrip(req)
	if err != nil {
		return failure(err)
	}
	defer response.Body.Close()
	if response.StatusCode < 200 || response.StatusCode >= 300 || response.Header.Get("Content-Encoding") != "" && response.Header.Get("Content-Encoding") != "identity" {
		return failed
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
		return failed
	}
	// An early response to a partial upload cannot count as a completed test.
	select {
	case err = <-written:
		if err != nil {
			return failure(err)
		}
	default:
		return failed
	}
	ready := <-connected
	return SpeedResult{Status: "ok", Bytes: size, SetupMS: float64(ready.Sub(start)) / 1e6, ElapsedMS: float64(time.Since(ready)) / 1e6}
}
