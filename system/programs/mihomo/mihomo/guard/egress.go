package lfguard

import (
	"bytes"
	"context"
	"crypto/tls"
	"errors"
	"io"
	"net"
	"net/http"
	"net/http/httptrace"
	"net/netip"
	"net/url"
	"os"
	"strconv"
	"strings"
	"sync/atomic"
	"syscall"
	"time"

	C "github.com/metacubex/mihomo/constant"
	"github.com/oschwald/maxminddb-golang"
)

// Raw addresses never leave the core. Retain a distinct IPv6 location
// only when its city or subdivision differs from IPv4.
type ObservedExit struct {
	country, region, city string
	v6Region, v6City      string
	issue                 string
	ipv4Only              bool
}

func (e ObservedExit) Complete() bool { return e.country != "" && e.city != "" && e.issue == "" }

func (e ObservedExit) Status() string {
	if e.Complete() {
		if e.ipv4Only {
			return "ready-ipv4"
		}
		return "ready"
	}
	if e.issue != "" {
		return e.issue
	}
	return "unavailable"
}

// Never lose an observed address family after an automatic switch or
// renewal. A dual-stack replacement may strengthen an IPv4 reference.
func (e ObservedExit) Compare(candidate ObservedExit) string {
	if !e.Complete() {
		return "unobserved"
	}
	if !candidate.Complete() {
		return candidate.Status()
	}
	if candidate.ipv4Only && !e.ipv4Only {
		return "ipv6-unavailable"
	}
	if e.country != candidate.country {
		return "different"
	}
	return "matched"
}

// Prefer a candidate that preserves every known city within the allowed country.
func (e ObservedExit) SameCity(candidate ObservedExit) bool {
	return e.Compare(candidate) == "matched" && e.region == candidate.region && e.city == candidate.city &&
		(e.ipv4Only || e.v6Region == candidate.v6Region && e.v6City == candidate.v6City)
}

// Use the same DB-IP City Lite fields and Hong Kong boundary as chain.location.
type cityRecord struct {
	Country struct {
		Code string `maxminddb:"iso_code"`
	} `maxminddb:"country"`
	City         cityNames   `maxminddb:"city"`
	Subdivisions []cityNames `maxminddb:"subdivisions"`
}

type cityNames struct {
	Names struct {
		English string `maxminddb:"en"`
	} `maxminddb:"names"`
}

func (r cityRecord) location(country string) ObservedExit {
	if country == "" || country != r.Country.Code {
		return ObservedExit{}
	}
	if country == "HK" {
		return ObservedExit{country: country, city: "Hong Kong"}
	}
	city := strings.TrimSpace(r.City.Names.English)
	switch strings.ToLower(city) {
	case "", "unknown", "n/a", "-":
		return ObservedExit{}
	}
	var region string
	if len(r.Subdivisions) > 0 {
		region = strings.TrimSpace(r.Subdivisions[0].Names.English)
	}
	if region == "" && (country == "US" || country == "JP") {
		return ObservedExit{}
	}
	return ObservedExit{country: country, region: region, city: city}
}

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
	case errors.As(err, &certificate):
		return "tls-certificate"
	case errors.Is(err, errTraceDial):
		return "dial"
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
	return measureSessions(ctx, leaf, timeout, len(resolvers), func(parent context.Context, index int) (context.Context, string) {
		resolver := resolvers[index]
		check, ok := WithSessionCheck(parent, resolver)
		if !ok {
			return parent, ""
		}
		return check, resolver
	})
}

func measureSessions(ctx context.Context, leaf C.Proxy, timeout time.Duration, count int,
	target func(context.Context, int) (context.Context, string)) HopSession {
	result := HopSession{Reason: "policy"}
	for i := 0; i < count && ctx.Err() == nil; i++ {
		check, resolver := target(ctx, i)
		if resolver == "" {
			continue
		}
		// Reserve a share of the remaining deadline for the backup.
		limit := timeout
		if deadline, ok := ctx.Deadline(); ok {
			if share := time.Until(deadline) / time.Duration(count-i); share < limit {
				limit = share
			}
		}
		result.Attempts++
		attempt, cancel := context.WithTimeout(check, limit)
		start := time.Now()
		_, err := leaf.URLTest(attempt, resolver, nil)
		result.Reason = SessionFailure(attempt, err)
		cancel()
		if result.Reason == "" {
			result.Delay = (time.Since(start) + time.Millisecond - 1).Milliseconds()
			if result.Delay == 0 {
				result.Delay = 1
			}
			break
		}
		if result.Reason == "node-auth" {
			break
		}
		if result.Attempts == 1 {
			result.Primary = result.Reason
		}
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
	var connected atomic.Bool
	if target.Is6() {
		req = req.WithContext(httptrace.WithClientTrace(ctx, &httptrace.ClientTrace{
			GotConn: func(httptrace.GotConnInfo) { connected.Store(true) },
		}))
	}
	res, err := transport.RoundTrip(req)
	if err != nil {
		failure := traceFailure(ctx, err)
		// Some IPv4-only relays accept CONNECT then close immediately.
		// A timeout, certificate error or failure after TLS cannot establish this.
		if target.Is6() && !connected.Load() && (failure == "dial" ||
			failure == "transport" && (errors.Is(err, io.EOF) || errors.Is(err, syscall.ECONNRESET))) {
			return nil, "no-ipv6-session"
		}
		return nil, failure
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

// The isolated chain helper carries its sample over its private pipe.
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

// Only the private helper pipe carries Sample. An empty second address
// requires two pre-TLS failures. All other partial reports omit Sample.
type hopObservation struct {
	Sample    []string `json:"sample,omitempty"`
	IPv4      string   `json:"ipv4"`
	IPv6      string   `json:"ipv6"`
	DNS       string   `json:"dns,omitempty"`
	DNSReason string   `json:"dns_reason,omitempty"`
}

type familyObservation struct {
	hopSample
	status string
}

func (p *policy) observeFamily(v4 bool, request func() ([]byte, string)) familyObservation {
	var first hopSample
	for attempt := 0; attempt < 2; attempt++ {
		body, failure := request()
		if !v4 && failure == "no-ipv6-session" {
			if attempt == 0 {
				_, second := request()
				if second != "" {
					return familyObservation{status: second}
				}
			}
			// One successful connection and one failure is ambiguous.
			return familyObservation{status: "transport"}
		}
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
	if v4.address.Is4() && v6.status == "no-ipv6-session" {
		return hopObservation{Sample: []string{v4.address.String(), "", v4.country}, IPv4: "ok", IPv6: v6.status}
	}
	if !v4.address.Is4() || !v6.address.Is6() {
		return hopObservation{IPv4: v4.status, IPv6: v6.status}
	}
	if v4.country != v6.country {
		return hopObservation{IPv4: "country-mismatch", IPv6: "country-mismatch"}
	}
	return hopObservation{Sample: []string{v4.address.String(), v6.address.String(), v4.country}, IPv4: "ok", IPv6: "ok"}
}

func ObserveHop(ctx context.Context, leaf C.Proxy, resolvers []string, baseline bool) hopObservation {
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
	return observePath(ctx, leaf, resolvers, baseline, func() hopObservation {
		result := make(chan familyObservation, 1)
		go func() { result <- sample("2606:4700:4700::1001") }()
		v4, v6 := sample("1.0.0.1"), <-result
		return combineHop(v4, v6)
	})
}

func observePath(ctx context.Context, leaf C.Proxy, resolvers []string, baseline bool, trace func() hopObservation) hopObservation {
	if len(resolvers) == 0 {
		return trace() // An entry has no resolver streams.
	}
	var report hopObservation
	var session HopSession
	if baseline {
		// Only a serving path in B can start its session alongside the two
		// address families. All three share the original four-second deadline.
		probe, cancel := context.WithCancel(ctx)
		defer cancel()
		done := make(chan HopSession, 1)
		go func() { done <- MeasureHopSession(probe, leaf, resolvers, HealthSessionTimeout) }()
		report = trace()
		if report.Sample == nil {
			cancel()
		}
		session = <-done
	} else {
		// Prove the path before contacting a resolver on a trial or recheck.
		report = trace()
		if report.Sample != nil {
			session = MeasureHopSession(ctx, leaf, resolvers, 1200*time.Millisecond)
		}
	}
	if report.Sample != nil {
		if session.Delay > 0 && ctx.Err() == nil {
			report.DNS = "ok"
		} else {
			report.Sample = nil
			report.DNS, report.DNSReason = "unavailable", session.Reason
			if ctx.Err() != nil {
				report.DNSReason = "timeout"
			}
		}
	}
	return report
}

func (p *policy) observeCity(v4 bool, request func() ([]byte, string), lookup func(hopSample) ObservedExit) ObservedExit {
	var first ObservedExit
	for attempt := 0; attempt < 2; attempt++ {
		body, failure := request()
		if !v4 && failure == "no-ipv6-session" && !first.Complete() {
			first.issue = failure
			continue
		}
		sample := hopTrace(body, v4)
		if failure != "" || !sample.address.IsValid() || p.blocked(sample.address) {
			if v4 {
				return ObservedExit{issue: "ipv4-unavailable"}
			}
			return ObservedExit{issue: "ipv6-unavailable"}
		}
		place := lookup(sample)
		if !place.Complete() || attempt > 0 && place != first {
			return ObservedExit{issue: "unknown-city"}
		}
		first = place
	}
	return first
}

func commonCity(a, b ObservedExit) ObservedExit {
	if !a.Complete() {
		return a
	}
	if b.issue == "no-ipv6-session" {
		a.ipv4Only = true
		return a
	}
	if !b.Complete() {
		return b
	}
	if a.country != b.country {
		return ObservedExit{issue: "unknown-city"}
	}
	if a.region != b.region || a.city != b.city {
		a.v6Region, a.v6City = b.region, b.city
	}
	return a
}

func ObserveExit(parent context.Context, leaf C.Proxy) ObservedExit {
	p := current.Load()
	if p == nil || !p.RequireProtectedTransport || p.Chain || p.ProxyOnly || p.SingleEgress || !ManagedDelay() {
		return ObservedExit{}
	}
	switch leaf.Type() {
	case C.Shadowsocks, C.Socks5, C.Http, C.Vmess, C.Vless, C.Trojan, C.Hysteria2, C.Tuic, C.AnyTLS:
	default:
		return ObservedExit{}
	}
	ctx, cancel := context.WithTimeout(parent, 2500*time.Millisecond)
	defer cancel()
	// The image builder supplies the read-only database. A subscription
	// cannot name a file or provide a city.
	db, err := maxminddb.Open(os.Getenv("LF_RULES_CITY_DB"))
	if err != nil {
		return ObservedExit{issue: "unknown-city"}
	}
	defer db.Close()
	lookup := func(sample hopSample) ObservedExit {
		var record cityRecord
		if db.Lookup(sample.address.AsSlice(), &record) != nil {
			return ObservedExit{}
		}
		return record.location(sample.country)
	}
	observe := func(address string) ObservedExit {
		target := netip.MustParseAddr(address)
		return p.observeCity(target.Is4(), func() ([]byte, string) {
			return traceBody(ctx, leaf, target)
		}, lookup)
	}
	v6 := make(chan ObservedExit, 1)
	go func() { v6 <- observe("2606:4700:4700::1001") }()
	return commonCity(observe("1.0.0.1"), <-v6)
}
