package lfguard

import (
	"context"
	"crypto/tls"
	"encoding/json"
	"errors"
	"strings"
	"testing"
	"time"

	"github.com/metacubex/mihomo/common/utils"
	C "github.com/metacubex/mihomo/constant"
)

type hopSessionLeaf struct {
	C.Proxy
	targets []string
	fail    error
	onTest  func(context.Context) error
}

func (p *hopSessionLeaf) URLTest(ctx context.Context, target string, _ utils.IntRanges[uint16]) (uint16, error) {
	if !SessionCheck(ctx, target) {
		panic("unapproved session")
	}
	p.targets = append(p.targets, target)
	if p.onTest != nil {
		return 1, p.onTest(ctx)
	}
	if len(p.targets) == 1 {
		return 0, p.fail
	}
	return 1, nil
}

func TestLFManagedBaselineSharesDeadlineWithSession(t *testing.T) {
	targets := []string{"https://1.1.1.1/dns-query", "https://8.8.8.8/dns-query"}
	if err := Configure(map[string]any{"prefixes": []string{"10.0.0.0/8"}, "delay-test-url": targets[0]}, targets...); err != nil {
		t.Fatal(err)
	}
	defer Configure(nil)
	trace := func() hopObservation {
		return hopObservation{Sample: []string{"8.8.8.8", "2001:4860:4860::8888", "US"}, IPv4: "ok", IPv6: "ok"}
	}
	ctx, cancel := context.WithTimeout(context.Background(), 4*time.Second)
	defer cancel()
	deadline, _ := ctx.Deadline()
	// Hold the trace until the backup starts. Serial sampling cannot pass.
	backup := make(chan struct{})
	leaf := &hopSessionLeaf{}
	leaf.onTest = func(attempt context.Context) error {
		end, ok := attempt.Deadline()
		if !ok || end.After(deadline) {
			t.Error("unbounded session")
		}
		if len(leaf.targets) == 1 {
			if deadline.Sub(end) < 1500*time.Millisecond || time.Until(end) <= 1200*time.Millisecond {
				t.Error("primary did not share the baseline budget with the backup")
			}
			return context.DeadlineExceeded
		}
		close(backup)
		return nil
	}
	got := observePath(ctx, leaf, targets, true, func() hopObservation {
		select {
		case <-backup:
		case <-ctx.Done():
			t.Fatal("slow trace starved the resolver checks")
		}
		return trace()
	})
	if got.Sample == nil || got.DNS != "ok" || len(leaf.targets) != 2 || leaf.targets[1] != targets[1] {
		t.Fatal("incomplete baseline or unnecessary retries", got)
	}
	leaf = &hopSessionLeaf{onTest: func(context.Context) error { return errors.New("private peer") }}
	got = observePath(ctx, leaf, targets, true, trace)
	if got.Sample != nil || got.DNS != "unavailable" || got.DNSReason != "transport" || len(leaf.targets) != 2 {
		t.Fatal("accepted a trace without a working resolver session", got)
	}
	leaf = &hopSessionLeaf{}
	observePath(ctx, leaf, nil, true, trace)
	observePath(ctx, leaf, targets, false, func() hopObservation { return hopObservation{IPv6: "invalid-country"} })
	if len(leaf.targets) != 0 {
		t.Fatal("an entry or unverified candidate opened a session")
	}
	got = observePath(ctx, leaf, targets, false, func() hopObservation {
		if len(leaf.targets) != 0 {
			t.Fatal("trial contacted a resolver before completing the trace")
		}
		return trace()
	})
	if len(leaf.targets) != 1 || got.DNS != "ok" {
		t.Fatal("trial did not check its primary resolver")
	}
}

func TestLFManagedFailedTraceCancelsBaselineSession(t *testing.T) {
	targets := []string{"https://1.1.1.1/dns-query", "https://8.8.8.8/dns-query"}
	if err := Configure(map[string]any{"prefixes": []string{"10.0.0.0/8"}, "delay-test-url": targets[0]}, targets...); err != nil {
		t.Fatal(err)
	}
	defer Configure(nil)
	ctx, cancel := context.WithTimeout(context.Background(), 4*time.Second)
	defer cancel()
	started := make(chan struct{}, 2)
	leaf := &hopSessionLeaf{onTest: func(attempt context.Context) error {
		started <- struct{}{}
		<-attempt.Done()
		if attempt.Err() != context.Canceled {
			t.Error("failed trace left a session running until timeout")
		}
		return attempt.Err()
	}}
	got := observePath(ctx, leaf, targets, true, func() hopObservation {
		select {
		case <-started:
		case <-ctx.Done():
			t.Fatal("missing concurrent session")
		}
		return hopObservation{IPv4: "ok", IPv6: "country-mismatch"}
	})
	if got.Sample != nil || got.DNS != "" || got.IPv6 != "country-mismatch" || len(leaf.targets) != 1 {
		t.Fatal("failed trace lost its reason or started a backup session", got)
	}
}

func TestLFManagedHopSessionFallback(t *testing.T) {
	targets := []string{"https://1.1.1.1/dns-query", "https://8.8.8.8/dns-query"}
	if err := Configure(map[string]any{"prefixes": []string{"10.0.0.0/8"}, "delay-test-url": targets[0]}, targets...); err != nil {
		t.Fatal(err)
	}
	defer Configure(nil)
	check := func(p *hopSessionLeaf, urls ...string) HopSession {
		return MeasureHopSession(context.Background(), p, urls, time.Second)
	}
	leaf := &hopSessionLeaf{}
	if r := check(leaf, targets...); r.Delay < 1 || r.Attempts != 1 || len(leaf.targets) != 1 {
		t.Fatal("healthy primary triggered a second session", r)
	}
	leaf = &hopSessionLeaf{fail: context.DeadlineExceeded}
	if r := check(leaf, targets...); r.Delay < 1 || r.Attempts != 2 || r.Reason != "" || leaf.targets[1] != targets[1] {
		t.Fatal("fallback did not recover the measurement", r)
	}
	leaf = &hopSessionLeaf{fail: errors.New("private peer")}
	if r := check(leaf, targets[0], "https://9.9.9.9/dns-query"); r.Delay != 0 || r.Reason != "transport" || len(leaf.targets) != 1 {
		t.Fatal("unapproved fallback or unsafe diagnostic", r)
	}
}

func TestLFManagedHopDiagnostics(t *testing.T) {
	p := &policy{}
	const a = "ip=8.8.8.8\nloc=US\n"
	const b = "ip=2001:4860:4860::8888\nloc=US\n"
	observe := func(v4 bool, bodies ...string) familyObservation {
		return p.observeFamily(v4, func() ([]byte, string) {
			body := bodies[0]
			bodies = bodies[1:]
			return []byte(body), ""
		})
	}
	v4 := observe(true, a, a)
	if o := combineHop(v4, observe(false, b, b)); len(o.Sample) != 3 || o.IPv4 != "ok" || o.IPv6 != "ok" {
		t.Fatal("stable observation unavailable")
	}
	for _, tc := range []struct{ first, second, reason string }{
		{a, a, "invalid-address"},
		{b, "ip=2001:4860:4860::8888\n", "invalid-country"},
		{b, "ip=2001:4860:4860::8844\nloc=US\n", "address-changed"},
		{b, strings.Replace(b, "US", "DE", 1), "country-changed"},
		{strings.Replace(b, "US", "DE", 1), strings.Replace(b, "US", "DE", 1), "country-mismatch"},
	} {
		o := combineHop(v4, observe(false, tc.first, tc.second))
		data, _ := json.Marshal(o)
		if o.IPv6 != tc.reason || o.Sample != nil || strings.Contains(string(data), "2001:") || strings.Contains(string(data), "8.8.") {
			t.Errorf("unexpected or identifying diagnostic for %s", tc.reason)
		}
	}
	for err, want := range map[error]string{
		context.DeadlineExceeded:                                           "timeout",
		errors.Join(errTraceDial, errors.New("private peer")):              "dial",
		&tls.CertificateVerificationError{Err: errors.New("private peer")}: "tls-certificate",
		errors.New("private peer"):                                         "transport",
	} {
		if traceFailure(context.Background(), err) != want {
			t.Errorf("missing trace failure category %s", want)
		}
	}
}

func TestLFManagedHopRequiresOneCountry(t *testing.T) {
	body := "ip=8.8.8.8\n"
	for _, loc := range []string{"", "loc=XX\n", "loc=??\n", "loc=US\nloc=DE\n", "loc=de\n", "loc=USA\n"} {
		if hopTrace([]byte(body+loc), true).address.IsValid() {
			t.Fatal("missing or ambiguous country accepted")
		}
	}
	if hopTrace([]byte(body+"loc=US\n"), true).country != "US" {
		t.Fatal("a complete observation was rejected")
	}
}

func TestLFManagedHopIPv4NeedsTwoFailedIPv6Sessions(t *testing.T) {
	const missing = "no-ipv6-session"
	p := &policy{}
	v4 := p.observeFamily(true, func() ([]byte, string) {
		return []byte("ip=8.8.8.8\nloc=US\n"), ""
	})
	for _, tc := range []struct{ first, second string }{
		{missing, missing}, {"", missing}, {missing, ""}, {missing, "timeout"},
		{missing, "tls-certificate"}, {"http-status", missing}, {"timeout", "timeout"},
	} {
		failures := []string{tc.first, tc.second}
		v6 := p.observeFamily(false, func() ([]byte, string) {
			failure := failures[0]
			failures = failures[1:]
			return []byte("ip=2001:4860:4860::8888\nloc=US\n"), failure
		})
		report := combineHop(v4, v6)
		if tc.first == missing && tc.second == missing {
			if len(failures) != 0 || len(report.Sample) != 3 || report.Sample[1] != "" ||
				report.IPv6 != missing || report.Sample[2] != "US" {
				t.Fatal("missing IPv4 reference")
			}
		} else if report.Sample != nil || report.IPv6 == missing {
			t.Error("accepted ambiguous IPv6 evidence", tc)
		}
	}
}

func TestLFManagedExitObservationsRequireOneCompletePublicAddressPerFamily(t *testing.T) {
	v4 := traceAddress([]byte("fl=dummy\nip=8.8.8.8\nhttp=http/1.1\n"), true)
	v6 := traceAddress([]byte("ip=2001:4860:4860::8888\n"), false)
	if !v4.Is4() || !v6.Is6() {
		t.Fatal("an incomplete reference must never match")
	}
	for _, line := range []string{"", "ip=8.8.8.8", "ip=8.8.8.8\nip=8.8.8.8\n", "ip=10.0.0.1\n",
		"ip=127.0.0.1\n", "ip=::ffff:8.8.8.8\n", "ip=2606:4700::1\n", "ip=foo\n", "ip=8.8.8.8\n" + strings.Repeat("x", 4096) + "\n"} {
		if traceAddress([]byte(line), true).IsValid() {
			t.Fatal("accepted a malformed or wrong-family observation")
		}
	}
	if traceAddress([]byte("ip=2001:4860:4860::8888%eth0\n"), false).IsValid() {
		t.Fatal("accepted a scoped observation")
	}
}

func TestLFManagedRulesCityProof(t *testing.T) {
	p := &policy{}
	place := func(country, region, city string) cityRecord {
		record := cityRecord{Subdivisions: make([]cityNames, 1)}
		record.Country.Code = country
		record.City.Names.English = city
		record.Subdivisions[0].Names.English = region
		return record
	}
	metro := place("JP", "Tokyo", "Tokyo")
	other := place("JP", "Osaka", "Osaka")
	if metro.location("US").Complete() || place("JP", "", "Tokyo").location("JP").Complete() ||
		place("US", "California", "unknown").location("US").Complete() ||
		place("HK", "", "Central").location("HK") != place("HK", "Kowloon", "Hong Kong").location("HK") {
		t.Fatal("inconsistent city normalization")
	}
	observe := func(v4 bool, second cityRecord, addresses ...string) ObservedExit {
		records := []cityRecord{metro, second}
		return p.observeCity(v4, func() ([]byte, string) {
			address := addresses[0]
			addresses = addresses[1:]
			if strings.HasPrefix(address, "!") {
				return nil, address[1:]
			}
			return []byte("ip=" + address + "\nloc=JP\n"), ""
		}, func(sample hopSample) ObservedExit {
			record := records[0]
			records = records[1:]
			return record.location(sample.country)
		})
	}
	v4 := observe(true, metro, "8.8.8.8", "8.8.4.4")
	v6 := observe(false, metro, "2001:4860:4860::8888", "2001:4860:4860::8844")
	if !commonCity(v4, v6).Complete() || commonCity(v4, v6) != metro.location("JP") {
		t.Fatal("same-city address rotation prevented recovery")
	}
	split := commonCity(v4, other.location("JP"))
	foreign := place("US", "California", "Oakland").location("US")
	if split.Status() != "ready" || !split.SameCity(split) || split.SameCity(v4) ||
		split.Compare(v4) != "matched" || split.Compare(foreign) != "different" {
		t.Fatal("same-country families must retain their distinct cities")
	}
	if commonCity(v4, foreign).Status() != "unknown-city" ||
		commonCity(v4, observe(false, metro, "8.8.8.8")).Status() != "ipv6-unavailable" ||
		observe(true, other, "8.8.8.8", "8.8.4.4").Complete() ||
		observe(true, metro, "10.0.0.1").Complete() {
		t.Fatal("accepted an incomplete, private, unstable or cross-country observation")
	}
	if data, _ := json.Marshal(v4); string(data) != "{}" {
		t.Fatal("exported location")
	}
	const missing = "!no-ipv6-session"
	single := commonCity(v4, observe(false, metro, missing, missing))
	dual := commonCity(v4, v6)
	if single.Status() != "ready-ipv4" || single.Compare(single) != "matched" ||
		single.Compare(dual) != "matched" || dual.Compare(single) != "ipv6-unavailable" ||
		single.Compare(other.location("JP")) != "matched" || single.Compare(foreign) != "different" ||
		!single.SameCity(split) || split.Compare(single) != "ipv6-unavailable" {
		t.Fatal("invalid IPv4 city comparison or downgrade of an existing IPv6 proof")
	}
	for _, attempts := range [][]string{
		{missing, "2001:4860:4860::8888"}, {"2001:4860:4860::8888", missing},
		{missing, "!timeout"}, {"!tls-certificate"}, {"!http-status"}, {missing, "invalid"},
	} {
		if commonCity(v4, observe(false, metro, attempts...)).Complete() {
			t.Fatal("incomplete or invalid IPv6 evidence accepted", attempts)
		}
	}
}
