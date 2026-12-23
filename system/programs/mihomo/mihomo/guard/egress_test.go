package lfguard

import (
	"context"
	"crypto/tls"
	"encoding/json"
	"errors"
	"strings"
	"testing"
)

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

func TestLFManagedExitObservationsRequireOneCompletePublicAddressPerFamily(t *testing.T) {
	v4 := traceAddress([]byte("fl=dummy\nip=8.8.8.8\nhttp=http/1.1\n"), true)
	v6 := traceAddress([]byte("ip=2001:4860:4860::8888\n"), false)
	if !(ObservedExit{v4, v6}).Complete() || (ObservedExit{v4: v4}).Complete() || (ObservedExit{v6: v6}).Complete() {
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
