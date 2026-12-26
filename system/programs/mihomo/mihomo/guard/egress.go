package lfguard

import (
	"bytes"
	"context"
	"crypto/tls"
	"errors"
	"io"
	"net"
	"net/http"
	"net/netip"
	"net/url"
	"strconv"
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

var errTraceDial = errors.New("trace dial failed")

// Return only fixed categories. Network errors can include the node, peer
// address or certificate contents.
func traceFailure(ctx context.Context, err error) string {
	var timeout net.Error
	var certificate *tls.CertificateVerificationError
	switch {
	case ctx.Err() != nil || errors.As(err, &timeout) && timeout.Timeout():
		return "timeout"
	case errors.Is(err, errTraceDial):
		return "dial"
	case errors.As(err, &certificate):
		return "tls-certificate"
	default:
		return "transport"
	}
}

type HopSession struct {
	Delay    int64  `json:"delay,omitempty"`
	Attempts int    `json:"attempts"`
	Primary  string `json:"primary,omitempty"`
	Reason   string `json:"reason,omitempty"`
}

// Both the watcher and an explicit preview require a session through the
// selected adapter. Measure only the successful attempt, never the time
// spent waiting for a previous resolver to fail.
func MeasureHopSession(ctx context.Context, leaf C.Proxy, resolvers []string, timeout time.Duration) HopSession {
	result := HopSession{Reason: "policy"}
	for _, resolver := range resolvers {
		check, ok := WithSessionCheck(ctx, resolver)
		if !ok {
			continue
		}
		if ctx.Err() != nil {
			break
		}
		result.Attempts++
		attempt, cancel := context.WithTimeout(check, timeout)
		start := time.Now()
		_, err := leaf.URLTest(attempt, resolver, nil)
		if err == nil && attempt.Err() == nil {
			result.Delay = (time.Since(start) + time.Millisecond - 1).Milliseconds()
			result.Reason = ""
			cancel()
			break
		}
		result.Reason = traceFailure(attempt, err)
		if result.Attempts == 1 {
			result.Primary = result.Reason
		}
		cancel()
	}
	return result
}

// The comparison is an independent HTTPS HEAD, never a substitute for
// a resolver session or a health proof. Only the host can supply the pinned IP.
func MeasureHopWeb(ctx context.Context, leaf C.Proxy, peer netip.Addr) HopSession {
	p := current.Load()
	result := HopSession{Attempts: 1, Reason: "policy"}
	if p == nil || !p.Chain || !p.RequireProtectedTransport || !validDelayURL(p.DelayTestURL, true) ||
		!peer.IsValid() || p.unsafe(peer) || p.blocked(peer) {
		return result
	}
	u, _ := url.Parse(p.DelayTestURL)
	port := u.Port()
	if port == "" {
		port = "443"
	}
	number, _ := strconv.ParseUint(port, 10, 16)
	transport := &http.Transport{DisableKeepAlives: true, DisableCompression: true, MaxResponseHeaderBytes: 16384,
		DialContext: func(_ context.Context, _, addr string) (net.Conn, error) {
			if addr != net.JoinHostPort(u.Hostname(), port) || ctx.Err() != nil {
				return nil, errTraceDial
			}
			conn, err := leaf.DialContext(ctx, &C.Metadata{
				NetWork: C.TCP, Type: C.INNER, DstIP: peer, DstPort: uint16(number), LFRuleDNS: true, LFDelay: true,
			})
			if err != nil {
				return nil, errors.Join(errTraceDial, err)
			}
			return conn, nil
		}}
	defer transport.CloseIdleConnections()
	req, err := http.NewRequestWithContext(ctx, http.MethodHead, p.DelayTestURL, nil)
	if err != nil {
		return result
	}
	start := time.Now()
	response, err := transport.RoundTrip(req)
	if err != nil {
		result.Reason = traceFailure(ctx, err)
		return result
	}
	defer response.Body.Close()
	if response.StatusCode < 200 || response.StatusCode >= 300 {
		result.Reason = "http-status"
		return result
	}
	result.Delay = (time.Since(start) + time.Millisecond - 1).Milliseconds()
	result.Reason = ""
	return result
}

// Force the destination family *inside* the approved remote adapter. Never
// dial the observer from the host, follow redirects or accept caller URLs.
func traceBody(ctx context.Context, leaf C.Proxy, target netip.Addr) ([]byte, string) {
	transport := &http.Transport{
		DisableKeepAlives: true, DisableCompression: true, MaxResponseHeaderBytes: 16384,
		DialContext: func(_ context.Context, _, addr string) (net.Conn, error) {
			if addr != "one.one.one.one:443" || ctx.Err() != nil {
				return nil, errors.New("invalid egress observation")
			}
			conn, err := leaf.DialContext(ctx, &C.Metadata{
				NetWork: C.TCP, Type: C.INNER, DstIP: target, DstPort: 443, LFRuleDNS: true, LFDelay: true,
			})
			if err != nil {
				return nil, errors.Join(errTraceDial, err)
			}
			return conn, nil
		},
	}
	defer transport.CloseIdleConnections()
	req, err := http.NewRequestWithContext(ctx, http.MethodGet, "https://one.one.one.one/cdn-cgi/trace", nil)
	if err != nil {
		return nil, "request"
	}
	req.Header.Set("Cache-Control", "no-store")
	req.Header.Set("User-Agent", "")
	res, err := transport.RoundTrip(req)
	if err != nil {
		return nil, traceFailure(ctx, err)
	}
	defer res.Body.Close()
	if res.StatusCode != http.StatusOK {
		return nil, "http-status"
	}
	body, err := io.ReadAll(io.LimitReader(res.Body, 4097))
	if err != nil {
		return nil, traceFailure(ctx, err)
	}
	return body, ""
}

func traceExit(ctx context.Context, leaf C.Proxy, target netip.Addr) netip.Addr {
	body, _ := traceBody(ctx, leaf, target)
	return traceAddress(body, target.Is4())
}

// Only the isolated probe command makes these observations. Never publish
// either address in a controller response or on disk.
type hopSample struct {
	address netip.Addr
	country string
}

func hopTrace(body []byte, v4 bool) hopSample {
	sample := hopSample{address: traceAddress(body, v4)}
	for _, line := range bytes.Split(body, []byte{'\n'}) {
		if value, found := bytes.CutPrefix(line, []byte("loc=")); found {
			code := string(bytes.TrimSuffix(value, []byte{'\r'}))
			if sample.country != "" || len(code) != 2 || code == "XX" || code == "ZZ" ||
				code[0] < 'A' || code[0] > 'Z' || code[1] < 'A' || code[1] > 'Z' {
				return hopSample{}
			}
			sample.country = code
		}
	}
	if sample.country == "" || !sample.address.IsValid() {
		return hopSample{}
	}
	return sample
}

// Only the private helper pipe carries Sample. A partial result contains
// diagnostics for both families and no addresses.
type hopObservation struct {
	Sample []string `json:"sample,omitempty"`
	IPv4   string   `json:"ipv4"`
	IPv6   string   `json:"ipv6"`
	DNS    string   `json:"dns,omitempty"`
}

type familyObservation struct {
	hopSample
	status string
}

func (p *policy) observeFamily(v4 bool, request func() ([]byte, string)) familyObservation {
	var first hopSample
	for attempt := 0; attempt < 2; attempt++ {
		body, failure := request()
		if failure != "" {
			return familyObservation{status: failure}
		}
		item := hopTrace(body, v4)
		switch {
		case !item.address.IsValid():
			if !traceAddress(body, v4).IsValid() {
				return familyObservation{status: "invalid-address"}
			}
			return familyObservation{status: "invalid-country"}
		case p.blocked(item.address):
			return familyObservation{status: "address-policy"}
		case attempt == 0:
			first = item
		case first.country != item.country:
			return familyObservation{status: "country-changed"}
		case first.address != item.address:
			return familyObservation{status: "address-changed"}
		}
	}
	return familyObservation{first, "ok"}
}

func combineHop(v4, v6 familyObservation) hopObservation {
	if !v4.address.Is4() || !v6.address.Is6() {
		return hopObservation{IPv4: v4.status, IPv6: v6.status}
	}
	if v4.country != v6.country {
		return hopObservation{IPv4: "country-mismatch", IPv6: "country-mismatch"}
	}
	return hopObservation{Sample: []string{v4.address.String(), v6.address.String(), v4.country}, IPv4: "ok", IPv6: "ok"}
}

func ObserveHop(ctx context.Context, leaf C.Proxy) hopObservation {
	p := current.Load()
	if p == nil || !p.RequireProtectedTransport || !p.Chain || !ManagedDelay() {
		return hopObservation{IPv4: "policy", IPv6: "policy"}
	}
	sample := func(address string) familyObservation {
		target := netip.MustParseAddr(address)
		return p.observeFamily(target.Is4(), func() ([]byte, string) {
			return traceBody(ctx, leaf, target)
		})
	}
	result := make(chan familyObservation, 1)
	go func() { result <- sample("2606:4700:4700::1001") }()
	v4, v6 := sample("1.0.0.1"), <-result
	return combineHop(v4, v6)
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
