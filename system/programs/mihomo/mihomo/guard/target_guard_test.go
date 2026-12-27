package lfguard

import (
	"context"
	"crypto/sha256"
	"crypto/x509"
	"encoding/json"
	"errors"
	"fmt"
	"net"
	"net/netip"
	"os"
	"path/filepath"
	"sync"
	"sync/atomic"
	"testing"
	"time"

	C "github.com/metacubex/mihomo/constant"
	D "github.com/miekg/dns"
)

func TestLFManagedRemoteGrantBindsPeerAndSource(t *testing.T) {
	node := map[string]any{"name": "node", "type": "vless", "tls": true, "server": "1.1.1.1",
		"reality-opts": map[string]any{"public-key": "AQEBAQEBAQEBAQEBAQEBAQEBAQEBAQEBAQEBAQEBAQE"}}
	peer := transportPeer(node)
	if peer == "" {
		t.Fatal("Reality identity was not recognized")
	}
	if err := Configure(map[string]any{"prefixes": []string{"10.0.0.0/8"},
		"remote-target-grants": []map[string]any{
			{"proxy": "node", "cidr": "10.0.0.0/24", "network": "udp", "ports": []int{443}, "inlets": []string{"SOCKS5"},
				"binding": map[string]string{"source": "registered", "peer": peer}},
			{"proxy": "node", "cidr": "10.0.0.0/24", "network": "udp", "ports": []int{444}, "inlets": []string{"SOCKS5"}},
		}}); err != nil {
		t.Fatal(err)
	}
	defer Configure(nil)
	m := &C.Metadata{DstIP: netip.MustParseAddr("10.0.0.5"), DstPort: 443, Type: C.SOCKS5, NetWork: C.UDP, LFLocalTarget: true}
	check := func(source string, allowed bool) {
		t.Helper()
		if err := CheckLeafEgress(m.Clone(), false, "node", GrantLeafIdentity(node, source)); (err == nil) != allowed {
			t.Fatalf("grant verdict with source %q differs: %v", source, err)
		}
	}
	check("registered", true)
	node["server"] = "2606:4700:4700::1111"
	node["lf-node-alternates"] = []any{"9.9.9.9"}
	check("registered", true)
	check("other", false)
	check("", false)
	node["reality-opts"] = map[string]any{"public-key": "AgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgI"}
	check("registered", false)
	m.DstPort = 444
	check("registered", true)
	m.DstPort, m.DstIP = 443, netip.MustParseAddr("203.0.113.10")
	check("registered", true)
}

func TestLFManagedGrantDoesNotUseAChainPinAsLeafEvidence(t *testing.T) {
	ca, leaf := &x509.Certificate{Raw: []byte("fake CA")}, &x509.Certificate{Raw: []byte("fake leaf")}
	identity := C.LFLeafIdentity{Source: "registered", Peer: fmt.Sprintf("trojan:tls-leaf:%x", sha256.Sum256(ca.Raw))}
	metadata := &C.Metadata{LFEgressIdentity: identity, LFGrantPeerRequired: true}
	ctx := BeginGrantTLS(context.Background(), metadata)
	if VerifyGrantTLS(ctx, []*x509.Certificate{leaf, ca}) == nil {
		t.Fatal("chain pin served as a bound leaf")
	}
	metadata.LFEgressIdentity, metadata.LFGrantPeerRequired = identity, false
	ctx = BeginGrantTLS(context.Background(), metadata)
	if err := VerifyGrantTLS(ctx, []*x509.Certificate{leaf, ca}); err != nil || !FinishGrantTLS(ctx, metadata) {
		t.Fatal("legacy public connection should retain its CA-chain verification", err)
	}
	if metadata.LFEgressIdentity != (C.LFLeafIdentity{}) {
		t.Fatal("association retained evidence of a leaf it did not verify")
	}
}

func TestDesktopFallbackUsesOnlyFreshSupervisorEvidenceForThisPrimary(t *testing.T) {
	primary, other := "https://primary.example/check", "https://other.example/check"
	internal := "http://internal.example/check"
	p := &policy{DelayTestURL: primary, HealthTestURLs: []string{primary, other, internal}}
	mode := []byte(`{"mode":"proxy","policy_version":3,"routing_epoch":2,"routing_requested":"rules","egress_epoch":1}`)
	generation := delayGeneration{Version: 3, Routing: 2}
	for _, tc := range []struct {
		primary, chosen string
		observed        float64
		ok              bool
		want            string
	}{
		{primary, other, 20, true, other}, {primary, other, 20, false, ""},
		{primary, other, 9, true, ""}, {primary, other, 90, true, ""},
		{other, other, 20, true, ""}, {primary, internal, 20, true, ""},
		{primary, "https://unlisted.example/check", 20, true, ""},
	} {
		lease := delayLease{delayGeneration: generation, Until: 92, Observed: tc.observed,
			Fallback: fmt.Sprintf("%x", sha256.Sum256([]byte(tc.primary+"\n"+tc.chosen)))}
		if !tc.ok {
			lease.Until = 80
		}
		if observedFallback(p, lease, mode, 10, 80) != tc.want {
			t.Fatalf("unexpected target for %+v", tc)
		}
	}
	lease := delayLease{delayGeneration: generation, Until: 92, Observed: 20,
		Fallback: fmt.Sprintf("%x", sha256.Sum256([]byte(primary+"\n"+other)))}
	for _, state := range []string{`{"mode":"blocked","policy_version":3,"routing_epoch":2}`,
		`{"mode":"proxy","policy_version":3,"routing_epoch":3}`,
		`{"mode":"proxy","policy_version":3,"routing_epoch":2,"routing_requested":"proxy-only","egress_epoch":1}`} {
		if observedFallback(p, lease, []byte(state), 10, 80) != "" {
			t.Fatal("revoked or previous routing generation retained its fallback", state)
		}
	}
}

func TestMagicDNSFollowsAuthenticatedSuffix(t *testing.T) {
	path := filepath.Join(t.TempDir(), "domain")
	p := &policy{MagicDNSSuffixFile: path}
	history := filepath.Join(filepath.Dir(path), "private-suffixes")
	if err := os.WriteFile(history, []byte("alpha.ts.net\nbeta.ts.net\n"), 0600); err != nil {
		t.Fatal(err)
	}
	for _, suffix := range []string{"alpha.ts.net", "beta.ts.net"} {
		lease := fmt.Sprintf(`{"suffix":%q,"ifindex":7,"until":%f,"sleep_epoch":"0"}`, suffix, bootSeconds()+30)
		if err := os.WriteFile(path, []byte(lease), 0600); err != nil {
			t.Fatal(err)
		}
		for _, name := range []string{suffix, "peer." + suffix} {
			if !p.matchesMagicDNS(name) {
				t.Fatal("missed current suffix", name)
			}
		}
		for _, name := range []string{"ts.net", "unrelated.ts.net", "not" + suffix, suffix + ".example", `peer\.` + suffix} {
			if p.matchesMagicDNS(name) {
				t.Fatal("matched unrelated suffix", name)
			}
		}
	}
	p.SingleEgress = true
	if p.matchesMagicDNS("peer.beta.ts.net") {
		t.Fatal("single egress inherited MagicDNS")
	}
	p.SingleEgress = false
	expired := fmt.Sprintf(`{"suffix":"beta.ts.net","ifindex":7,"until":%f,"sleep_epoch":"0"}`, bootSeconds()-1)
	if err := os.WriteFile(path, []byte(expired), 0600); err != nil {
		t.Fatal(err)
	}
	if p.matchesMagicDNS("peer.beta.ts.net") || !p.privateMagicDNS("peer.beta.ts.net") {
		t.Fatal("expired suffix must remain private without a wire grant")
	}
	if err := os.Remove(path); err != nil {
		t.Fatal(err)
	}
	if p.matchesMagicDNS("peer.beta.ts.net") {
		t.Fatal("revoked suffix still matched")
	}
	if p.privateMagicDNS("peer.other.ts.net") || p.privateMagicDNS("notalpha.ts.net") {
		t.Fatal("public sibling suffix unexpectedly protected")
	}
}

func TestSharedDomainFilter(t *testing.T) {
	file := filepath.Join(t.TempDir(), "domains")
	if err := os.WriteFile(file, []byte("ads.example\nmetrics.home.arpa\n_under.example\n"), 0600); err != nil {
		t.Fatal(err)
	}
	ConfigureT(t, map[string]any{
		"prefixes": []string{"10.0.0.0/8"}, "allowed-domains": []string{"home.arpa"},
		"blocked-domains-file": file, "blocked-domains": []string{"again.ok.ads.example", "192.168.1.1"},
		"blocked-domain-exceptions": []string{"ok.ads.example"},
	})
	for _, host := range []string{"ads.example", "Pixel.ADS.example.", "again.ok.ads.example", "metrics.home.arpa", "_under.example"} {
		if CheckDomain(host) == nil {
			t.Fatal("blocked name allowed", host)
		}
		for _, network := range []C.NetWork{C.TCP, C.UDP} {
			metadata := &C.Metadata{Host: host, Type: C.SOCKS5, NetWork: network}
			if _, err := Protect(context.Background(), metadata, metadata, nil); err == nil {
				t.Fatal("proxy dial bypassed domain filter", host, network)
			}
		}
	}
	for _, host := range []string{"ok.ads.example", "a.ok.ads.example", "notads.example", "ads.example.org"} {
		if err := CheckDomain(host); err != nil {
			t.Fatal(host, err)
		}
	}
	literal := &C.Metadata{Host: "192.168.1.1", Type: C.SOCKS5}
	if result, err := Protect(context.Background(), literal, literal, nil); err != nil || result.DstIP.String() != "192.168.1.1" || result.Host != "" {
		t.Fatal("suffix filter changed intentional literal-IP access", result, err)
	}
	for _, invalid := range []string{"/nonexistent/lf-blocklist", file} {
		if invalid == file {
			_ = os.WriteFile(file, []byte("bad/domain\n"), 0600)
		}
		if Configure(map[string]any{"prefixes": []string{"10.0.0.0/8"}, "blocked-domains-file": invalid}) == nil {
			t.Fatal("invalid blocklist accepted")
		}
		if CheckDomain("ads.example") == nil {
			t.Fatal("invalid update removed active filter")
		}
	}
}

func ConfigureT(t *testing.T, value map[string]any) {
	t.Helper()
	if err := Configure(value); err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { _ = Configure(nil) })
}

func TestValidatorBudgetsCannotBeBorrowedThroughApplicationInlets(t *testing.T) {
	ConfigureT(t, map[string]any{"prefixes": []string{"127.0.0.0/8"},
		"local-target-cidrs": []string{"127.0.0.0/8", "::1/128"}, "validator-ports": []uint16{1055, 1056, 1057, 1058}})
	for _, address := range []string{"127.0.0.1", "::1", "::ffff:127.0.0.1"} {
		for _, network := range []C.NetWork{C.TCP, C.UDP} {
			for _, port := range []uint16{1055, 1056, 1057, 1058} {
				m := &C.Metadata{Type: C.SOCKS5, NetWork: network, DstIP: netip.MustParseAddr(address), DstPort: port, LFLocalTarget: true}
				if err := CheckEgress(m, true, "DIRECT"); err == nil {
					t.Fatal("application borrowed DNS role", m)
				}
				m.Type = C.INNER
				if err := CheckEgress(m, true, "DIRECT"); err != nil {
					t.Fatal("internal DNS refused", err)
				}
			}
		}
	}
}

func TestProtectedTargets(t *testing.T) {
	ConfigureT(t, map[string]any{"prefixes": []string{"10.0.0.0/8", "100.64.0.0/10", "192.168.0.0/16", "fc00::/7"},
		"allowed-domains": []string{"home.arpa"}})
	for _, address := range []string{"10.1.2.3", "100.100.100.100", "127.0.0.1", "169.254.169.254", "0.0.0.0", "::", "::1", "fe80::1", "fd12::1", "::ffff:192.168.1.1", "224.0.0.1"} {
		t.Run(address, func(t *testing.T) {
			metadata := &C.Metadata{Host: "public.example", Type: C.SOCKS5, NetWork: C.TCP}
			lookup := func(context.Context, string) ([]netip.Addr, error) {
				return []netip.Addr{netip.MustParseAddr("203.0.113.42"), netip.MustParseAddr(address)}, nil
			}
			if _, err := Protect(context.Background(), metadata, metadata, lookup); err == nil {
				t.Fatal("private/mixed answer accepted")
			}
		})
	}
	metadata := &C.Metadata{Host: "public.example", Type: C.TUN, DNSMode: C.DNSFakeIP}
	lookup := func(context.Context, string) ([]netip.Addr, error) {
		return []netip.Addr{netip.MustParseAddr("2001:db8::42")}, nil
	}
	result, err := Protect(context.Background(), metadata, metadata, lookup)
	if err != nil || result.Host != "" || result.DstIP.String() != "2001:db8::42" || metadata.Host == "" {
		t.Fatal("checked IP not pinned on a clone", result, err)
	}
	// Exhausted/empty lookups cannot authorize an unchecked second resolution.
	metadata = &C.Metadata{Host: "public.example", Type: C.TUN, DNSMode: C.DNSFakeIP}
	failed := func(context.Context, string) ([]netip.Addr, error) { return nil, errors.New("no DNS") }
	empty := func(context.Context, string) ([]netip.Addr, error) { return nil, nil }
	for name, resolve := range map[string]func(context.Context, string) ([]netip.Addr, error){"error": failed, "empty": empty} {
		result, err := Protect(context.Background(), metadata, metadata, resolve)
		if err == nil || result != nil {
			t.Fatal(name, "unresolved dial must fail closed", result, err)
		}
	}
	// Local suffixes still require a local, validated and pinned resolution.
	metadata.Host = "printer.home.arpa"
	if _, err := Protect(context.Background(), metadata, metadata, failed); err == nil {
		t.Fatal("unresolved local name accepted")
	}
	metadata.Host = "nothome.arpa"
	private := func(context.Context, string) ([]netip.Addr, error) {
		return []netip.Addr{netip.MustParseAddr("192.168.1.1")}, nil
	}
	if _, err := Protect(context.Background(), metadata, metadata, private); err == nil {
		t.Fatal("suffix boundary bypass")
	}
	metadata.Host = "public.example"
	metadata.DstIP = netip.MustParseAddr("10.1.2.3")
	if _, err := Protect(context.Background(), metadata, metadata, nil); err == nil {
		t.Fatal("pre-resolved private address accepted")
	}
	metadata.Type = C.INNER
	if _, err := Protect(context.Background(), metadata, metadata, nil); err != nil {
		t.Fatal("recursive DNS infrastructure intercepted")
	}
}

// A transient error gets one retry; persistent failure never grants a dial.
func TestUnresolvedDialFailsClosed(t *testing.T) {
	ConfigureT(t, map[string]any{"prefixes": []string{"10.0.0.0/8", "100.64.0.0/10", "192.168.0.0/16"}})
	metadata := &C.Metadata{Host: "peer.example", Type: C.SOCKS5, NetWork: C.TCP}
	calls := 0
	lookup := func(context.Context, string) ([]netip.Addr, error) {
		calls++
		return nil, errors.New("no DNS")
	}
	result, err := Protect(context.Background(), metadata, metadata, lookup)
	if err == nil || result != nil || calls != 2 {
		t.Fatal("unresolved dial must fail after one retry", result, err, calls)
	}
	calls = 0
	recovered := func(context.Context, string) ([]netip.Addr, error) {
		calls++
		if calls == 1 {
			return nil, errors.New("temporary failure")
		}
		return []netip.Addr{netip.MustParseAddr("203.0.113.42")}, nil
	}
	result, err = Protect(context.Background(), metadata, metadata, recovered)
	if err != nil || result.Host != "" || result.DstIP.String() != "203.0.113.42" || calls != 2 {
		t.Fatal("validated retry did not pin target", result, err, calls)
	}
	resolve := func(context.Context, string) ([]netip.Addr, error) {
		return []netip.Addr{netip.MustParseAddr("100.100.100.100")}, nil
	}
	if _, err := Protect(context.Background(), metadata, metadata, resolve); err == nil {
		t.Fatal("carrier-grade NAT answer accepted")
	}
}

func TestProxyOnlyDirectScope(t *testing.T) {
	ConfigureT(t, map[string]any{"prefixes": []string{"10.0.0.0/8"}, "proxy-only": true})
	for _, kind := range []C.Type{C.HTTP, C.HTTPS, C.SOCKS5, C.TUN, C.TPROXY} {
		for _, network := range []C.NetWork{C.TCP, C.UDP} {
			if CheckDirect(&C.Metadata{Type: kind, NetWork: network}) == nil {
				t.Fatal("application direct egress allowed", kind, network)
			}
		}
	}
	if err := CheckDirect(&C.Metadata{Type: C.INNER}); err != nil {
		t.Fatal(err)
	}
	for _, network := range []C.NetWork{C.TCP, C.UDP} {
		if CheckDirect(&C.Metadata{Type: C.INNER, NetWork: network, LFRuleDNS: true}) == nil {
			t.Fatal("rule-routed DNS DIRECT was treated as bootstrap", network)
		}
	}
	if err := Configure(map[string]any{"prefixes": []string{"10.0.0.0/8"}, "proxy-only": false}); err != nil {
		t.Fatal(err)
	}
	if err := CheckDirect(&C.Metadata{Type: C.HTTP}); err != nil {
		t.Fatal(err)
	}
	for _, network := range []C.NetWork{C.TCP, C.UDP} {
		if err := CheckDirect(&C.Metadata{Type: C.INNER, NetWork: network, LFRuleDNS: true}); err != nil {
			t.Fatal("split-mode DNS DIRECT must remain available", network, err)
		}
	}
}

func TestSpecialAndTranslatedDNSAnswers(t *testing.T) {
	ConfigureT(t, map[string]any{"prefixes": []string{"10.0.0.0/8", "169.254.0.0/16", "192.168.0.0/16"}})
	metadata := &C.Metadata{Host: "external.example", Type: C.SOCKS5}
	for _, address := range []string{"240.0.0.1", "255.255.255.255", "198.18.0.1", "198.19.255.254", "192.0.0.8", "192.0.0.170", "::a9fe:a9fe", "64:ff9b::a9fe:a9fe", "64:ff9b::c0a8:101", "64:ff9b::f000:1", "64:ff9b:1::1", "2001::1", "2002:c0a8:101::1"} {
		lookup := func(context.Context, string) ([]netip.Addr, error) {
			return []netip.Addr{netip.MustParseAddr(address)}, nil
		}
		if _, err := Protect(context.Background(), metadata, metadata, lookup); err == nil {
			t.Fatal("special DNS target accepted", address)
		}
	}
	for _, address := range []string{"192.0.0.9", "192.0.0.10", "64:ff9b::808:808", "2001:4860:4860::8888"} {
		lookup := func(context.Context, string) ([]netip.Addr, error) {
			return []netip.Addr{netip.MustParseAddr(address)}, nil
		}
		if _, err := Protect(context.Background(), metadata, metadata, lookup); err != nil {
			t.Fatal("public anycast/NAT64 target rejected", address, err)
		}
	}
}

func TestInvalidConfigurationRetainsProtection(t *testing.T) {
	ConfigureT(t, map[string]any{"prefixes": []string{"10.0.0.0/8"}})
	for _, bad := range []map[string]any{
		{}, {"prefixes": []string{"invalid"}},
		{"prefixes": []string{"10.0.0.0/8"}, "allowed-domains": []string{"*.example.com"}},
		{"prefixes": []string{"10.0.0.0/8"}, "magic-dns-suffix-file": "/tmp/domain"},
		{"prefixes": []string{"10.0.0.0/8"}, "unknown": true},
	} {
		if err := Configure(bad); err == nil {
			t.Fatal("invalid guard policy accepted", bad)
		}
		m := &C.Metadata{Host: "public.example", DstIP: netip.MustParseAddr("10.1.2.3")}
		if _, err := Protect(context.Background(), m, m, nil); err == nil {
			t.Fatal("invalid update disabled protection")
		}
	}
}

func TestLiteralAndInternalEgressAuthorization(t *testing.T) {
	ConfigureT(t, map[string]any{
		"prefixes":           []string{"10.0.0.0/8", "100.64.0.0/10", "192.168.0.0/16", "fc00::/7"},
		"allowed-domains":    []string{"home.arpa"},
		"local-target-cidrs": []string{"192.168.0.0/16", "127.0.0.0/8", "fc00::/7"},
		"fake-ip-prefix":     "203.0.114.0/24",
		"nat64-prefixes":     []string{"2001:db8:64::/96", "2001:db8:aa00::/40"},
		"remote-target-grants": []map[string]any{{"proxy": "node", "cidr": "192.168.1.20/32",
			"inlets": []string{"SOCKS5"}, "network": "tcp", "ports": []uint16{443}}},
	})
	for _, network := range []C.NetWork{C.TCP, C.UDP} {
		for _, address := range []string{"192.168.1.1", "::ffff:192.168.1.1", "127.0.0.1", "fd12::1"} {
			for _, hostForm := range []bool{false, true} {
				m := &C.Metadata{Type: C.SOCKS5, NetWork: network, DstPort: 80}
				if hostForm {
					m.Host = address
				} else {
					m.DstIP = netip.MustParseAddr(address)
				}
				result, err := Protect(context.Background(), m, m, nil)
				if err != nil {
					t.Fatal(address, err)
				}
				if err = CheckEgress(result, true, "renamed-direct"); err != nil {
					t.Fatal(address, err)
				}
				if err = CheckEgress(result, false, "node"); err == nil {
					t.Fatal("remote internal literal allowed", address)
				}
				result.Type = C.TPROXY
				if err = CheckEgress(result, true, "DIRECT"); err == nil {
					t.Fatal("guest inherited host local grant")
				}
			}
		}
	}
	for _, address := range []string{"169.254.169.254", "::ffff:169.254.169.254", "169.254.170.2", "100.100.100.200", "fd00:ec2::254",
		"0.1.2.3", "0.0.0.0", "::", "224.0.0.1", "ff02::1", "198.18.0.5", "203.0.114.5", "240.0.0.1",
		"64:ff9b::c0a8:101", "2001:db8:64::7f00:1", "2001:db8:aac0:a801:1::", "fe80::1%eth0"} {
		m := &C.Metadata{Host: address, Type: C.HTTP}
		if _, err := Protect(context.Background(), m, m, nil); err == nil {
			t.Fatal("unsafe literal accepted", address)
		}
	}
	m := &C.Metadata{Host: "printer.home.arpa", Type: C.SOCKS5, NetWork: C.TCP, DstPort: 443}
	resolve := func(context.Context, string) ([]netip.Addr, error) {
		return []netip.Addr{netip.MustParseAddr("192.168.1.20")}, nil
	}
	pinned, err := Protect(context.Background(), m, m, resolve)
	if err != nil || pinned.Host != "" {
		t.Fatal("internal name not pinned", pinned, err)
	}
	if err = CheckEgress(pinned, false, "node"); err != nil {
		t.Fatal(err)
	}
	for _, change := range []func(*C.Metadata){
		func(m *C.Metadata) { m.DstPort = 80 }, func(m *C.Metadata) { m.Type = C.HTTP },
		func(m *C.Metadata) { m.NetWork = C.UDP }, func(m *C.Metadata) { m.DstIP = netip.MustParseAddr("192.168.1.21") },
	} {
		copy := pinned.Clone()
		change(copy)
		if CheckEgress(copy, false, "node") == nil {
			t.Fatal("grant scope widened", copy)
		}
	}
	if CheckEgress(pinned, false, "other-node") == nil {
		t.Fatal("wrong proxy allowed")
	}
	// A direct/local grant cannot turn a public name's rebinding answer into
	// an internal-target authorization.
	m.Host = "public.example"
	if _, err = Protect(context.Background(), m, m, resolve); err == nil {
		t.Fatal("public rebinding used remote grant")
	}
}

func TestTranslatedTargetsAndConfiguration(t *testing.T) {
	ConfigureT(t, map[string]any{"prefixes": []string{"10.0.0.0/8"},
		"nat64-prefixes": []string{"2001:db8:64::/96", "2001:db8:aa00::/40"}})
	for _, address := range []string{"64:ff9b::808:808", "2001:db8:64::808:808", "2001:db8:aa08:808::"} {
		m := &C.Metadata{DstIP: netip.MustParseAddr(address), Type: C.TUN}
		result, err := Protect(context.Background(), m, m, nil)
		if err != nil {
			t.Fatal(address, err)
		}
		if err = CheckEgress(result, false, "node"); err != nil {
			t.Fatal(address, err)
		}
	}
	for _, bad := range []map[string]any{
		{"local-target-cidrs": []string{"192.168.1.1/24"}},
		{"local-target-cidrs": []string{"0.0.0.0/0"}},
		{"nat64-prefixes": []string{"2001:db8::/72"}},
		{"fake-ip-prefix": "198.18.0.1/16"},
		{"remote-target-grants": []map[string]any{{"proxy": "node", "cidr": "192.168.1.1/32", "network": "tcp", "ports": []int{0}, "inlets": []string{"INNER"}}}},
	} {
		bad["prefixes"] = []string{"10.0.0.0/8"}
		if Configure(bad) == nil {
			t.Fatal("invalid authorization accepted", bad)
		}
	}
}

// RFC 6052's six placements, including the u octet at bits 64..71.
func TestNAT64Formats(t *testing.T) {
	for _, tc := range []struct{ prefix, public, private string }{
		{"2001:db8::/32", "2001:db8:808:808::", "2001:db8:c0a8:101::"},
		{"2001:db8:aa00::/40", "2001:db8:aa08:808:8::", "2001:db8:aac0:a801:1::"},
		{"2001:db8:aa::/48", "2001:db8:aa:808:8:800::", "2001:db8:aa:c0a8:1:100::"},
		{"2001:db8:aa:bb00::/56", "2001:db8:aa:bb08:8:808::", "2001:db8:aa:bbc0:a8:101::"},
		{"2001:db8:aa:bb::/64", "2001:db8:aa:bb:8:808:800:0", "2001:db8:aa:bb:c0:a801:100:0"},
		{"2001:db8:aa:bb::/96", "2001:db8:aa:bb::808:808", "2001:db8:aa:bb::c0a8:101"},
	} {
		t.Run(tc.prefix, func(t *testing.T) {
			ConfigureT(t, map[string]any{"prefixes": []string{"10.0.0.0/8"}, "nat64-prefixes": []string{tc.prefix}})
			for _, entry := range []struct {
				address string
				allow   bool
			}{{tc.public, true}, {tc.private, false}} {
				m := &C.Metadata{DstIP: netip.MustParseAddr(entry.address), Type: C.TUN}
				result, err := Protect(context.Background(), m, m, nil)
				if (err == nil) != entry.allow {
					t.Fatal(entry, err)
				}
				if err == nil {
					if err = CheckEgress(result, false, "node"); err != nil {
						t.Fatal(err)
					}
				}
			}
		})
	}
}

func TestLocalAuthorizationCanBeRemoved(t *testing.T) {
	ConfigureT(t, map[string]any{"prefixes": []string{"10.0.0.0/8"}})
	m := &C.Metadata{DstIP: netip.MustParseAddr("127.0.0.1"), Type: C.HTTP}
	result, err := Protect(context.Background(), m, m, nil)
	if err != nil {
		t.Fatal(err)
	}
	if CheckEgress(result, true, "DIRECT") == nil {
		t.Fatal("empty local CIDRs authorized a local target")
	}
}

type lfCandidateConn struct{ C.Conn }

func (*lfCandidateConn) Close() error { return nil }

func TestValidatedCandidatesFallbackAndIsolation(t *testing.T) {
	ConfigureT(t, map[string]any{"prefixes": []string{"10.0.0.0/8"}})
	defer Configure(nil)
	for _, answers := range [][]string{
		{"203.0.113.11", "203.0.113.10"},
		{"203.0.113.11", "2001:db8::10"},
		{"2001:db8::11", "2001:db8::10"},
	} {
		ips := []netip.Addr{}
		for _, text := range answers {
			ips = append(ips, netip.MustParseAddr(text))
		}
		metadata := &C.Metadata{Host: "fallback.example", DstPort: 443, NetWork: C.TCP, Type: C.SOCKS5}
		protected, err := Protect(context.Background(), metadata, metadata,
			func(context.Context, string) ([]netip.Addr, error) { return ips, nil })
		if err != nil {
			t.Fatal(err)
		}
		attempts := 0
		conn, err := DialTCP(context.Background(), protected, func(ctx context.Context, target *C.Metadata) (C.Conn, error) {
			attempts++
			if target.Host != "" || len(target.LFCandidates) != 0 {
				t.Fatal("target was not pinned")
			}
			if err := CheckEgress(target, false, "actual-leaf"); err != nil {
				t.Fatal(err)
			}
			if target.DstIP != ips[len(ips)-1] {
				return nil, errors.New("first address unavailable")
			}
			return &lfCandidateConn{}, nil
		})
		if err != nil || conn == nil || attempts != 2 {
			t.Fatalf("fallback: %v, %d", err, attempts)
		}
		if protected.DstIP != ips[len(ips)-1] {
			t.Fatal("successful target was not retained")
		}
	}
	metadata := &C.Metadata{Host: "mixed.example", NetWork: C.TCP, Type: C.SOCKS5}
	if _, err := Protect(context.Background(), metadata, metadata,
		func(context.Context, string) ([]netip.Addr, error) {
			return []netip.Addr{netip.MustParseAddr("203.0.113.10"), netip.MustParseAddr("10.0.0.1")}, nil
		}); err == nil {
		t.Fatal("mixed public/private answer accepted")
	}
	metadata.NetWork = C.UDP
	result, err := Protect(context.Background(), metadata, metadata,
		func(context.Context, string) ([]netip.Addr, error) {
			return []netip.Addr{netip.MustParseAddr("203.0.113.10")}, nil
		})
	if err != nil || len(result.LFCandidates) != 0 {
		t.Fatal("UDP gained per-packet fallback")
	}
}

func TestProviderNodesRequireCertificateValidation(t *testing.T) {
	ConfigureT(t, map[string]any{"prefixes": []string{"10.0.0.0/8"}})
	defer Configure(nil)
	if CheckProxy(map[string]any{"name": "node", "skip-cert-verify": true}) == nil {
		t.Fatal("insecure node accepted")
	}
	if CheckProxy(map[string]any{"name": "node", "tls": map[string]any{"skip-cert-verify": true}}) == nil {
		t.Fatal("nested insecure node accepted")
	}
	if err := Configure(map[string]any{"prefixes": []string{"10.0.0.0/8"}, "insecure-proxy-exceptions": []string{"node"}}); err == nil {
		t.Fatal("obsolete TLS exception was accepted")
	}
	if CheckProxy(map[string]any{"name": "node", "server": "changed.example", "skip-cert-verify": true}) == nil {
		t.Fatal("same-named replacement disabled verification")
	}
	if CheckProxy(map[string]any{"name": "replacement", "skip-cert-verify": true}) == nil {
		t.Fatal("renamed replacement disabled verification")
	}
	if err := CheckProxy(map[string]any{"name": "node", "skip-cert-verify": false}); err != nil {
		t.Fatal(err)
	}
}

func TestStrictInletRejectsDirectAndPrivate(t *testing.T) {
	ConfigureT(t, map[string]any{"prefixes": []string{"10.0.0.0/8", "192.168.0.0/16"},
		"strict-inlets": []string{"lf-strict"}, "local-target-cidrs": []string{"192.168.0.0/16"}})
	for _, network := range []C.NetWork{C.TCP, C.UDP} {
		strict := &C.Metadata{Type: C.HTTP, NetWork: network, InName: "lf-strict", DstIP: netip.MustParseAddr("1.1.1.1"), DstPort: 443}
		if CheckDirect(strict) == nil || CheckEgress(strict, true, "renamed-direct") == nil {
			t.Fatal("strict DIRECT accepted")
		}
		if err := CheckEgress(strict, false, "remote"); err != nil {
			t.Fatal(err)
		}
		strict.DstIP, strict.LFLocalTarget = netip.MustParseAddr("192.168.1.1"), true
		if CheckEgress(strict, false, "remote") == nil {
			t.Fatal("strict private target accepted")
		}
		ordinary := &C.Metadata{Type: C.HTTP, NetWork: network, DstIP: netip.MustParseAddr("1.1.1.1")}
		if err := CheckDirect(ordinary); err != nil {
			t.Fatal("ordinary Rule routing changed", err)
		}
	}
}

func TestManagedPlaintextCredentialsAreRefused(t *testing.T) {
	ConfigureT(t, map[string]any{"prefixes": []string{"10.0.0.0/8"},
		"reject-plaintext-credentials": true})
	for _, kind := range []string{"http", "socks5"} {
		node := map[string]any{"name": "test", "type": kind, "username": "fixture", "password": "dummy"}
		if CheckProxy(node) == nil {
			t.Fatal("plaintext authentication accepted")
		}
		node["tls"] = true
		if err := CheckProxy(node); err != nil {
			t.Fatal(err)
		}
	}
}

func TestRequiredNodeTransport(t *testing.T) {
	ConfigureT(t, map[string]any{"prefixes": []string{"10.0.0.0/8"}, "require-protected-node-transport": true,
		"wireguard-relay": map[string]any{"address": "1.1.1.1", "port": 1080}})
	for _, node := range []map[string]any{
		{"type": "socks5"},
		{"type": "socks5", "tls": true, "UDP": true},
		{"type": "http", "tls": "true"},
		{"type": "http", "tls": true, "TLS": true},
		{"type": "http", "tls": true, "SKIP_CERT_VERIFY": 1},
		{"type": "http", "tls": true, "options": map[string]any{"\u017fkip_cert_verify": true}},
		{"type": "ss", "cipher": "none", "password": "test"},
		{"type": "ss", "cipher": "aes-128-gcm", "password": " "},
		{"type": "vmess", "cipher": "none", "alterId": 0},
		{"type": "vmess", "cipher": "aes-128-gcm", "alterId": 0, "uuid": "00000000-0000-0000-0000-000000000000"},
		{"type": "vless", "tls": true, "network": "xhttp"},
		{"type": "tuic", "DISABLE_SNI": "true"},
		{"type": "tuic", "ip": "9.9.9.9"},
		{"type": "hysteria2", "realm_opts": map[string]any{"service": "alternate.example"}},
		{"type": "socks5", "udp": true, "server": "1.1.1.1", "port": 1080},
	} {
		if CheckProxy(node) == nil {
			t.Fatalf("accepted an unprotected transport: %v", node)
		}
	}
	for _, node := range []map[string]any{
		{"type": "socks5", "tls": true, "udp": false},
		{"type": "ss", "cipher": "aes-128-gcm", "password": "fixture", "udp": true},
		{"type": "vmess", "cipher": "auto", "alterId": 0, "uuid": "b1b79275-9dea-4046-93b7-b06d7bc594a6"},
		{"type": "vless", "tls": true, "network": "grpc"},
		{"type": "trojan", "network": "ws"},
		{"type": "tuic", "disable-sni": false},
	} {
		if err := CheckProxy(node); err != nil {
			t.Fatalf("rejected a protected transport: %v (%v)", node, err)
		}
	}
}

func TestFixedTransportDoesNotDependOnItsOwnDNS(t *testing.T) {
	for _, tc := range []struct {
		kind          string
		single, chain bool
	}{
		{"tuic", false, false},
		{"tuic", true, false},
		{"trojan", false, true},
	} {
		t.Run(tc.kind, func(t *testing.T) {
			ConfigureT(t, map[string]any{
				"prefixes": []string{"10.0.0.0/8"}, "require-protected-node-transport": true,
				"proxy-only": tc.single, "single-egress": tc.single, "chain": tc.chain,
				"identity-dnssec": "127.0.0.1:1059",
			})
			opts := map[string]any{"ENABLE": true}
			node := map[string]any{"type": tc.kind, "ECH_OPTS": opts}
			if err := CheckProxy(node); (err != nil) != (tc.single || tc.chain) {
				t.Fatalf("dynamic ECH: %v", err)
			}
			opts["CONFIG"] = "AEX+"
			if err := CheckProxy(node); err != nil {
				t.Fatalf("inline ECH: %v", err)
			}
			opts["config"] = ""
			if CheckProxy(node) == nil {
				t.Fatal("accepted conflicting ECH config aliases")
			}
		})
	}
}

func TestGUITransportFixture(t *testing.T) {
	contents, err := os.ReadFile(os.Getenv("LF_MANAGED_TEST_TRANSPORT"))
	if err != nil {
		t.Fatal(err)
	}
	var cases []struct {
		Accept bool
		Node   map[string]any
	}
	if err := json.Unmarshal(contents, &cases); err != nil {
		t.Fatal(err)
	}
	ConfigureT(t, map[string]any{"prefixes": []string{"10.0.0.0/8"}, "require-protected-node-transport": true})
	for _, item := range cases {
		if err := CheckProxy(item.Node); (err == nil) != item.Accept {
			t.Errorf("%s: accepted = %t, want %t", item.Node["name"], err == nil, item.Accept)
		}
	}
}

func TestWireGuardOnlyAllowsItsExactRelay(t *testing.T) {
	ConfigureT(t, map[string]any{
		"prefixes": []string{"10.0.0.0/8"}, "require-protected-node-transport": true,
		"proxy-only": true, "single-egress": true,
		"wireguard-relay": map[string]any{"address": "1.1.1.1", "port": 1080},
	})
	node := map[string]any{"type": "socks5", "udp": true, "server": "1.1.1.1", "port": 1080}
	if err := CheckProxy(node); err != nil {
		t.Fatal(err)
	}
	for _, alternative := range []map[string]any{
		{"type": "socks5", "udp": true, "server": "1.1.1.1", "port": 1081},
		{"type": "socks5", "udp": true, "server": "9.9.9.9", "port": 1080},
		{"type": "socks5", "tls": true, "server": "1.1.1.1", "port": 1080},
		{"type": "http", "tls": true, "server": "1.1.1.1", "port": 1080},
	} {
		if CheckProxy(alternative) == nil {
			t.Fatalf("authorized an alternative adapter for the tunnel: %v", alternative)
		}
	}
}

// A page load or a GUI delay-test batch asks the validator for the same name
// many times at once. Both families are asked once, one carrying records is
// enough, and the answer is shared until the policy changes.
func TestValidatedAnswersShareOneLookupAndOneFamily(t *testing.T) {
	listener, err := net.Listen("tcp", "127.0.0.1:0")
	if err != nil {
		t.Fatal(err)
	}
	var queries atomic.Int32
	started := make(chan struct{})
	server := &D.Server{Listener: listener, Net: "tcp", NotifyStartedFunc: func() { close(started) },
		Handler: D.HandlerFunc(func(w D.ResponseWriter, r *D.Msg) {
			queries.Add(1)
			// Keep both concurrent callers in flight so they observe the shared
			// lookup rather than a completed cache entry.
			time.Sleep(50 * time.Millisecond)
			name, kind := r.Question[0].Name, r.Question[0].Qtype
			reply := new(D.Msg).SetReply(r)
			switch name {
			case "dual.example.":
				if kind == D.TypeA {
					record, _ := D.NewRR(name + " 60 IN A 203.0.113.10")
					reply.Answer = []D.RR{record}
				} else {
					// A failed family must not hide the answer in the other.
					reply.Rcode = D.RcodeServerFailure
				}
			case "v6only.example.":
				if kind == D.TypeAAAA {
					record, _ := D.NewRR(name + " 60 IN AAAA 2001:db8::10")
					reply.Answer = []D.RR{record}
				}
			default:
				reply.Rcode = D.RcodeServerFailure
			}
			_ = w.WriteMsg(reply)
		})}
	go func() { _ = server.ActivateAndServe() }()
	defer server.Shutdown()
	select {
	case <-started:
	case <-time.After(time.Second):
		t.Fatal("validator startup")
	}
	ConfigureT(t, map[string]any{"prefixes": []string{"10.0.0.0/8"}, "local-dnssec": listener.Addr().String()})

	var group sync.WaitGroup
	answers := make([][]netip.Addr, 2)
	failures := make([]error, 2)
	for index := range answers {
		group.Add(1)
		go func(index int) {
			defer group.Done()
			answers[index], failures[index] = validatedIPs(context.Background(), "dual.example")
		}(index)
	}
	group.Wait()
	if count := queries.Load(); count != 2 {
		t.Fatal("both families were not asked exactly once", count)
	}
	for index := range answers {
		if failures[index] != nil || len(answers[index]) != 1 || answers[index][0].String() != "203.0.113.10" {
			t.Fatalf("answer %d: %v %v", index, answers[index], failures[index])
		}
	}
	if _, err := validatedIPs(context.Background(), "dual.example"); err != nil || queries.Load() != 2 {
		t.Fatal("validated answer was not reused", err, queries.Load())
	}
	if ips, err := validatedIPs(context.Background(), "v6only.example"); err != nil || len(ips) != 1 || ips[0].String() != "2001:db8::10" {
		t.Fatal("NODATA family blocked the answer", ips, err)
	}
	if _, err := validatedIPs(context.Background(), "bogus.example"); err == nil {
		t.Fatal("refused answer authorised a dial")
	}
}
