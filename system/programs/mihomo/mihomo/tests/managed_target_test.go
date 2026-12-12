package adapter

import (
	"context"
	"errors"
	"net"
	"net/http"
	"net/http/httptest"
	"net/netip"
	"strconv"
	"strings"
	"sync/atomic"
	"testing"

	"github.com/metacubex/mihomo/adapter/outbound"
	"github.com/metacubex/mihomo/component/ca"
	"github.com/metacubex/mihomo/component/lfguard"
	"github.com/metacubex/mihomo/component/resolver"
	"github.com/metacubex/mihomo/component/trie"
	C "github.com/metacubex/mihomo/constant"
)

type lfTargetLeaf struct {
	C.ProxyAdapter
	name   string
	kind   C.AdapterType
	calls  int
	target *C.Metadata
}

func TestLFManagedSpeedPinsOnlyPublicAnswersOnRequestedLeaf(t *testing.T) {
	if err := lfguard.Configure(map[string]any{
		"prefixes": []string{"10.0.0.0/8"}, "delay-test-url": "https://probe.fixture/test",
	}); err != nil {
		t.Fatal(err)
	}
	defer lfguard.Configure(nil)
	previous := resolver.DefaultHosts
	defer func() { resolver.DefaultHosts = previous }()
	for _, address := range []string{"1.1.1.1", "10.0.0.1"} {
		hosts := trie.New[resolver.HostValue]()
		if err := hosts.Insert("speed.cloudflare.com", resolver.HostValue{IPs: []netip.Addr{netip.MustParseAddr(address)}}); err != nil {
			t.Fatal(err)
		}
		resolver.DefaultHosts = resolver.NewHosts(hosts)
		for _, kind := range []C.AdapterType{C.Direct, C.Selector, C.Socks5} {
			leaf := &lfTargetLeaf{kind: kind, name: "requested"}
			result := lfguard.MeasureSpeed(context.Background(), NewProxy(leaf), "download", "batch")
			if result.Status != "failed" {
				t.Fatal("fixture never supplies a connection")
			}
			if kind == C.Socks5 && address == "1.1.1.1" {
				if leaf.calls != 1 || leaf.target.Host != "" || leaf.target.DstIP.String() != address || leaf.target.DstPort != 443 {
					t.Fatalf("unexpected speed test destination: %d %+v", leaf.calls, leaf.target)
				}
			} else if leaf.calls != 0 {
				t.Fatal("dialed a non-leaf or private address")
			}
		}
	}
}

type lfDelayTestLeaf struct{ *outbound.Base }

func (p lfDelayTestLeaf) DialContext(ctx context.Context, _ *C.Metadata) (C.Conn, error) {
	conn, err := (&net.Dialer{}).DialContext(ctx, "tcp", p.Addr())
	if err != nil {
		return nil, err
	}
	return outbound.NewConn(conn, p), nil
}

func TestLFManagedUnifiedDelayRejectsSecondRedirect(t *testing.T) {
	var requests atomic.Int32
	server := httptest.NewTLSServer(http.HandlerFunc(func(w http.ResponseWriter, _ *http.Request) {
		if requests.Add(1) == 1 {
			w.WriteHeader(http.StatusNoContent)
			return
		}
		w.Header().Set("Location", "/elsewhere")
		w.WriteHeader(http.StatusFound)
	}))
	defer server.Close()
	if err := ca.AddCertificate(string(server.Certificate().Raw)); err != nil {
		t.Fatal(err)
	}
	defer ca.ResetCertificate()
	const target = "https://example.com/latency"
	// Validate a public answer while the fixture leaf connects only to the test server.
	hosts := trie.New[resolver.HostValue]()
	if err := hosts.Insert("example.com", resolver.HostValue{IPs: []netip.Addr{netip.MustParseAddr("1.1.1.1")}}); err != nil {
		t.Fatal(err)
	}
	previousHosts := resolver.DefaultHosts
	resolver.DefaultHosts = resolver.NewHosts(hosts)
	defer func() { resolver.DefaultHosts = previousHosts }()
	if err := lfguard.Configure(map[string]any{
		"prefixes": []string{"10.0.0.0/8"}, "delay-test-url": target,
	}); err != nil {
		t.Fatal(err)
	}
	defer lfguard.Configure(nil)
	previous := UnifiedDelay.Load()
	UnifiedDelay.Store(true)
	defer UnifiedDelay.Store(previous)
	leaf := lfDelayTestLeaf{outbound.NewBase(outbound.BaseOption{
		Name: "fixture", Addr: server.Listener.Addr().String(), Type: C.Socks5,
	})}
	if _, err := NewProxy(leaf).URLTest(lfguard.WithInteractiveDelay(context.Background()), target, nil); err == nil || requests.Load() != 2 {
		t.Fatalf("unified delay made %d requests and returned %v", requests.Load(), err)
	}
	requests.Store(0)
	if _, err := NewProxy(leaf).URLTest(lfguard.WithHealthDelay(context.Background()), target, nil); err != nil || requests.Load() != 1 {
		t.Fatalf("recovery probe made %d requests and returned %v", requests.Load(), err)
	}
}

func TestLFManagedAuthenticatedHTTPTransport(t *testing.T) {
	server := httptest.NewTLSServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.Method != http.MethodConnect {
			http.Error(w, "CONNECT required", http.StatusMethodNotAllowed)
			return
		}
		w.WriteHeader(http.StatusOK)
	}))
	defer server.Close()
	if err := ca.AddCertificate(string(server.Certificate().Raw)); err != nil {
		t.Fatal(err)
	}
	defer ca.ResetCertificate()
	if err := lfguard.Configure(map[string]any{
		"prefixes": []string{"10.0.0.0/8"}, "require-protected-node-transport": true,
	}); err != nil {
		t.Fatal(err)
	}
	defer lfguard.Configure(nil)
	host, number, err := net.SplitHostPort(strings.TrimPrefix(server.URL, "https://"))
	if err != nil {
		t.Fatal(err)
	}
	port, err := strconv.Atoi(number)
	if err != nil {
		t.Fatal(err)
	}
	node := map[string]any{"name": "secure", "type": "http", "server": host, "port": port}
	if _, err := ParseProxy(node); err == nil {
		t.Fatal("guest-facing parser accepted cleartext, credential-free HTTP")
	}
	node["tls"] = true
	request := &C.Metadata{DstIP: netip.MustParseAddr("203.0.113.10"), DstPort: 443, Type: C.INNER, NetWork: C.TCP}
	dial := func() (C.Conn, error) {
		proxy, err := ParseProxy(node)
		if err != nil {
			t.Fatal(err)
		}
		return proxy.DialContext(context.Background(), request)
	}
	conn, err := dial()
	if err != nil {
		t.Fatalf("verified HTTPS CONNECT failed: %v", err)
	}
	conn.Close()
	node["sni"] = "mismatch.invalid"
	if conn, err := dial(); err == nil {
		conn.Close()
		t.Fatal("HTTPS CONNECT accepted a different certificate identity")
	}
	node["skip-cert-verify"] = true
	if _, err := ParseProxy(node); err == nil {
		t.Fatal("certificate verification bypassed the transport floor")
	}
}

func TestLFManagedRemoteGrantUsesTheVerifiedTLSLeaf(t *testing.T) {
	var calls atomic.Int32
	server := httptest.NewTLSServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.Method != http.MethodConnect {
			t.Error("unexpected HTTP method", r.Method)
		}
		calls.Add(1)
		w.WriteHeader(http.StatusOK)
	}))
	defer server.Close()
	host, port, err := net.SplitHostPort(server.Listener.Addr().String())
	if err != nil {
		t.Fatal(err)
	}
	pin := ca.CalculateFingerprint(server.Certificate().Raw)
	if err := lfguard.Configure(map[string]any{"prefixes": []string{"10.0.0.0/8"},
		"remote-target-grants": []map[string]any{{"proxy": "node", "cidr": "10.0.0.0/24", "network": "tcp",
			"ports": []int{443}, "inlets": []string{"HTTP"}, "binding": map[string]string{"source": "registered", "peer": "http:tls-leaf:" + pin}}}}); err != nil {
		t.Fatal(err)
	}
	defer lfguard.Configure(nil)
	node := map[string]any{"name": "node", "type": "http", "server": host, "port": port, "tls": true, "fingerprint": pin}
	request := &C.Metadata{DstIP: netip.MustParseAddr("10.0.0.5"), DstPort: 443, Type: C.HTTP, NetWork: C.TCP}
	dial := func(source string) error {
		proxy, err := ParseProxy(node, WithLFSource(source))
		if err != nil {
			t.Fatal(err)
		}
		conn, err := proxy.DialContext(context.Background(), request.Clone())
		if conn != nil {
			conn.Close()
		}
		return err
	}
	if err := dial("registered"); err != nil {
		t.Fatal(err)
	}
	for _, source := range []string{"", "other"} {
		if err := dial(source); err == nil {
			t.Fatal("same-name unregistered node used the grant", source)
		}
	}
	node["fingerprint"] = strings.Repeat("a", 64)
	if err := dial("registered"); err == nil || calls.Load() != 1 {
		t.Fatalf("unexpected private CONNECTs after leaf changed: %d", calls.Load())
	}
}

func (p *lfTargetLeaf) Name() string        { return p.name }
func (p *lfTargetLeaf) Type() C.AdapterType { return p.kind }
func (p *lfTargetLeaf) DialContext(_ context.Context, m *C.Metadata) (C.Conn, error) {
	p.calls++
	p.target = m.Clone()
	return nil, errors.New("fixture dial")
}
func (p *lfTargetLeaf) ListenPacketContext(_ context.Context, m *C.Metadata) (C.PacketConn, error) {
	p.calls++
	p.target = m.Clone()
	return nil, errors.New("fixture dial")
}

type lfTargetGroup struct {
	C.ProxyAdapter
	selected C.Proxy
}

func (p *lfTargetGroup) Type() C.AdapterType { return C.Selector }
func (p *lfTargetGroup) DialContext(ctx context.Context, m *C.Metadata) (C.Conn, error) {
	return p.selected.DialContext(ctx, m)
}
func (p *lfTargetGroup) ListenPacketContext(ctx context.Context, m *C.Metadata) (C.PacketConn, error) {
	return p.selected.ListenPacketContext(ctx, m)
}

func TestLFManagedTargetChecksActualLeaf(t *testing.T) {
	if err := lfguard.Configure(map[string]any{"prefixes": []string{"10.0.0.0/8"},
		"local-target-cidrs": []string{"127.0.0.0/8"}}); err != nil {
		t.Fatal(err)
	}
	defer lfguard.Configure(nil)
	direct := &lfTargetLeaf{name: "renamed", kind: C.Direct}
	remote := &lfTargetLeaf{name: "DIRECT", kind: C.Socks5} // names never confer direct authority
	choice := &lfTargetGroup{}
	nested := NewProxy(&lfTargetGroup{selected: NewProxy(choice)})
	for _, network := range []C.NetWork{C.TCP, C.UDP} {
		m := &C.Metadata{DstIP: netip.MustParseAddr("127.0.0.1"), DstPort: 80, Type: C.SOCKS5, NetWork: network}
		dial := func() {
			if network == C.TCP {
				nested.DialContext(context.Background(), m)
			} else {
				nested.ListenPacketContext(context.Background(), m)
			}
		}
		choice.selected = NewProxy(remote)
		dial()
		if remote.calls != 0 {
			t.Fatal("nested remote leaf received internal target")
		}
		before := direct.calls
		choice.selected = NewProxy(direct)
		dial()
		if direct.calls != before+1 || direct.target.Host != "" || direct.target.DstIP != m.DstIP {
			t.Fatal("local leaf lost compatibility/pinning")
		}
		choice.selected = NewProxy(remote)
		dial()
		if remote.calls != 0 {
			t.Fatal("changed group inherited direct authority")
		}
		m.DstIP = netip.MustParseAddr("203.0.113.10")
		dial()
		if remote.calls == 0 {
			t.Fatal("public literal was blocked")
		}
		remote.calls = 0
	}
}
