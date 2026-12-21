package lfguard

import (
	"bytes"
	"context"
	"errors"
	"io"
	"net"
	"net/http"
	"net/netip"
	"time"

	C "github.com/metacubex/mihomo/constant"
)

// The addresses are private to the running core. A partial observation cannot
// authorize a trial, even when only one address family works on the uplink.
type ObservedExit struct {
	v4, v6 netip.Addr
}

func (e ObservedExit) Complete() bool { return e.v4.Is4() && e.v6.Is6() }

func traceAddress(body []byte, v4 bool) netip.Addr {
	var ip netip.Addr
	if len(body) > 4096 || !bytes.HasSuffix(body, []byte("\n")) {
		return ip
	}
	for _, line := range bytes.Split(body, []byte{'\n'}) {
		value, found := bytes.CutPrefix(line, []byte("ip="))
		if !found {
			continue
		}
		if ip.IsValid() {
			return netip.Addr{}
		}
		var err error
		ip, err = netip.ParseAddr(string(bytes.TrimSuffix(value, []byte{'\r'})))
		if err != nil || ip.Zone() != "" || ip.Is4In6() || ip.Is4() != v4 ||
			!ip.IsGlobalUnicast() || ip.IsPrivate() {
			return netip.Addr{}
		}
	}
	return ip
}

// Force the destination family *inside* the approved remote adapter. Never
// dial the observer from the host, follow redirects or accept caller URLs.
func traceExit(ctx context.Context, leaf C.Proxy, target netip.Addr) netip.Addr {
	transport := &http.Transport{
		DisableKeepAlives: true, DisableCompression: true, MaxResponseHeaderBytes: 16384,
		DialContext: func(_ context.Context, _, addr string) (net.Conn, error) {
			if addr != "one.one.one.one:443" || ctx.Err() != nil {
				return nil, errors.New("invalid egress observation")
			}
			return leaf.DialContext(ctx, &C.Metadata{
				NetWork: C.TCP, Type: C.INNER, DstIP: target, DstPort: 443, LFRuleDNS: true, LFDelay: true,
			})
		},
	}
	defer transport.CloseIdleConnections()
	req, err := http.NewRequestWithContext(ctx, http.MethodGet, "https://one.one.one.one/cdn-cgi/trace", nil)
	if err != nil {
		return netip.Addr{}
	}
	req.Header.Set("Cache-Control", "no-store")
	req.Header.Set("User-Agent", "")
	res, err := transport.RoundTrip(req)
	if err != nil {
		return netip.Addr{}
	}
	defer res.Body.Close()
	if res.StatusCode != http.StatusOK {
		return netip.Addr{}
	}
	body, err := io.ReadAll(io.LimitReader(res.Body, 4097))
	if err != nil {
		return netip.Addr{}
	}
	return traceAddress(body, target.Is4())
}

func ObserveExit(parent context.Context, leaf C.Proxy) ObservedExit {
	p := current.Load()
	if p == nil || !p.RequireProtectedTransport || p.ProxyOnly || p.SingleEgress || !ManagedDelay() {
		return ObservedExit{}
	}
	switch leaf.Type() {
	case C.Shadowsocks, C.Socks5, C.Http, C.Vmess, C.Vless, C.Trojan, C.Hysteria2, C.Tuic, C.AnyTLS:
	default:
		return ObservedExit{}
	}
	ctx, cancel := context.WithTimeout(parent, 2500*time.Millisecond)
	defer cancel()
	// Use two fresh connections per family to catch rotating pools.
	observe := func(address string) netip.Addr {
		target := netip.MustParseAddr(address)
		first := traceExit(ctx, leaf, target)
		if !first.IsValid() || p.blocked(first) || first != traceExit(ctx, leaf, target) {
			return netip.Addr{}
		}
		return first
	}
	v6 := make(chan netip.Addr, 1)
	go func() { v6 <- observe("2606:4700:4700::1001") }()
	return ObservedExit{observe("1.0.0.1"), <-v6}
}
