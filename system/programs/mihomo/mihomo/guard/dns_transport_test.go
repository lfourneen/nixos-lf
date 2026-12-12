package dns

import (
	"context"
	"net"
	"sync/atomic"
	"testing"
	"testing/synctest"
	"time"

	"github.com/metacubex/mihomo/component/trie"
	D "github.com/miekg/dns"
)

type lfRawTransportClient struct {
	calls     atomic.Int32
	address   string
	last      *D.Msg
	delay     time.Duration
	rcode     int
	truncated bool
}

func (c *lfRawTransportClient) Address() string  { return "local test" }
func (c *lfRawTransportClient) ResetConnection() {}
func (c *lfRawTransportClient) ExchangeContext(ctx context.Context, request *D.Msg) (*D.Msg, error) {
	c.calls.Add(1)
	c.last = request.Copy()
	if c.delay > 0 {
		select {
		case <-ctx.Done():
			return nil, ctx.Err()
		case <-time.After(c.delay):
		}
	}
	reply := new(D.Msg).SetReply(request)
	reply.Rcode, reply.Truncated = c.rcode, c.truncated
	if c.address != "" {
		record, _ := D.NewRR(request.Question[0].Name + " 60 IN A " + c.address)
		reply.Answer = []D.RR{record}
	}
	return reply, nil
}

type lfSlowTransportClient struct {
	stopped atomic.Int32
	calls   atomic.Int32
}

func (c *lfSlowTransportClient) Address() string  { return "local timeout test" }
func (c *lfSlowTransportClient) ResetConnection() {}
func (c *lfSlowTransportClient) ExchangeContext(ctx context.Context, _ *D.Msg) (*D.Msg, error) {
	c.calls.Add(1)
	<-ctx.Done()
	c.stopped.Add(1)
	return nil, ctx.Err()
}

func TestLFManagedTransportValidationFallback(t *testing.T) {
	remote := &lfRawTransportClient{rcode: D.RcodeServerFailure}
	validation := &lfRawTransportClient{address: "203.0.113.7"}
	service := &lfTransportService{
		resolver: NewResolverFromClient(remote), validation: NewResolverFromClient(validation),
	}
	request := new(D.Msg)
	request.SetQuestion("example.", D.TypeDNSKEY)
	reply, err := service.ServeMsg(context.Background(), request)
	if err != nil || reply == nil || len(reply.Answer) != 1 {
		t.Fatal("validation material did not fall back to DIRECT", reply, err)
	}
	if address := reply.Answer[0].(*D.A).A.String(); address != "203.0.113.7" {
		t.Fatalf("validation material came from the wrong resolver: %s", address)
	}
	if remote.calls.Load() < 1 || validation.calls.Load() != 1 {
		t.Fatalf("validation material did not try the leaf then DIRECT: remote=%d validation=%d",
			remote.calls.Load(), validation.calls.Load())
	}

	// Application records still use the selected leaf when it answers.
	leaf := &lfRawTransportClient{address: "203.0.113.8"}
	service = &lfTransportService{resolver: NewResolverFromClient(leaf),
		validation: NewResolverFromClient(validation)}
	application := new(D.Msg)
	application.SetQuestion("application.example.", D.TypeA)
	if _, err := service.ServeMsg(context.Background(), application); err != nil {
		t.Fatal(err)
	}
	if leaf.calls.Load() != 1 || validation.calls.Load() != 1 {
		t.Fatalf("application query used the validation resolver: leaf=%d validation=%d",
			leaf.calls.Load(), validation.calls.Load())
	}
}

func TestLFManagedTransportValidationUsesAlternate(t *testing.T) {
	for _, primary := range []*lfRawTransportClient{
		{rcode: D.RcodeServerFailure}, {rcode: D.RcodeRefused}, {truncated: true},
	} {
		synctest.Test(t, func(t *testing.T) {
			alternate := &lfRawTransportClient{delay: 800 * time.Millisecond}
			direct := &lfRawTransportClient{}
			service := lfValidationService(primary, alternate, direct)
			start := time.Now()
			request := new(D.Msg).SetQuestion("first.example.", D.TypeDS)
			reply, err := service.ServeMsg(context.Background(), request)
			if err != nil || !lfUsableValidationReply(reply) || time.Since(start) != alternate.delay ||
				primary.calls.Load() != 1 || alternate.calls.Load() != 1 || direct.calls.Load() != 0 {
				t.Fatal("fast failure did not leave the remaining budget to the alternate")
			}
			if !alternate.last.CheckingDisabled || !alternate.last.IsEdns0().Do() || request.IsEdns0() != nil {
				t.Fatal("alternate lost DNSSEC flags or changed the caller's request")
			}
		})
	}
}

func lfValidationService(primary, alternate, direct dnsClient) *lfTransportService {
	return &lfTransportService{resolver: NewResolverFromClient(primary),
		alternate: NewResolverFromClient(alternate), validation: NewResolverFromClient(direct)}
}

func TestLFManagedTransportValidationFailuresStayLocal(t *testing.T) {
	primary := &lfRawTransportClient{rcode: D.RcodeServerFailure}
	alternate := &lfRawTransportClient{rcode: D.RcodeRefused}
	direct := &lfRawTransportClient{}
	service := lfValidationService(primary, alternate, direct)
	query := new(D.Msg).SetQuestion("first.example.", D.TypeDS)
	if _, err := service.ServeMsg(context.Background(), query); err != nil || direct.calls.Load() != 1 ||
		alternate.calls.Load() != 1 || service.directUntil.Load() != nil {
		t.Fatal("a refusal must affect only this question", err)
	}
	domestic := &lfRawTransportClient{rcode: D.RcodeServerFailure}
	domains := trie.New[[]dnsClient]()
	if err := domains.Insert("domestic.example", []dnsClient{domestic}); err != nil {
		t.Fatal(err)
	}
	service.resolver.policy = []dnsPolicy{domainTriePolicy{domains}}
	query.SetQuestion("domestic.example.", D.TypeDNSKEY)
	if _, err := service.ServeMsg(context.Background(), query); err == nil || domestic.calls.Load() != 1 ||
		primary.calls.Load() != 1 || alternate.calls.Load() != 1 || direct.calls.Load() != 1 {
		t.Fatal("explicit policy failure escaped its resolver")
	}
	primary.rcode = D.RcodeNameError
	query.SetQuestion("second.example.", D.TypeDNSKEY)
	if reply, err := service.ServeMsg(context.Background(), query); err != nil || reply.Rcode != D.RcodeNameError ||
		primary.calls.Load() != 2 || alternate.calls.Load() != 1 || direct.calls.Load() != 1 {
		t.Fatal("unrelated validation did not preserve the primary's negative answer")
	}
	primary.rcode = D.RcodeRefused
	fixed := &lfTransportService{resolver: service.resolver}
	if _, err := fixed.ServeMsg(context.Background(), query); err == nil || primary.calls.Load() != 3 {
		t.Fatal("fixed exit failed to propagate its only resolver's error")
	}
}

func TestLFManagedTransportValidationRace(t *testing.T) {
	for _, primaryWins := range []bool{false, true} {
		synctest.Test(t, func(t *testing.T) {
			slow, winner, direct := &lfSlowTransportClient{}, &lfRawTransportClient{}, &lfRawTransportClient{}
			service := lfValidationService(slow, winner, direct)
			want := 500 * time.Millisecond
			if primaryWins {
				want = 750 * time.Millisecond
				winner.delay = want
				service.resolver, service.alternate = service.alternate, service.resolver
			}
			start := time.Now()
			reply, err := service.ServeMsg(context.Background(), new(D.Msg).SetQuestion("first.example.", D.TypeDS))
			synctest.Wait()
			if err != nil || !lfUsableValidationReply(reply) || time.Since(start) != want ||
				winner.calls.Load() != 1 || slow.stopped.Load() != 1 || direct.calls.Load() != 0 {
				t.Fatal("the first usable proxy answer should cancel its peer without going direct", err)
			}
		})
	}
}

func TestLFManagedTransportValidationSingleTimeout(t *testing.T) {
	for _, primaryTimesOut := range []bool{false, true} {
		synctest.Test(t, func(t *testing.T) {
			slow := &lfSlowTransportClient{}
			refused := &lfRawTransportClient{rcode: D.RcodeRefused}
			direct := &lfRawTransportClient{}
			service := lfValidationService(slow, refused, direct)
			if !primaryTimesOut {
				service.resolver, service.alternate = service.alternate, service.resolver
			}
			_, err := service.ServeMsg(context.Background(), new(D.Msg).SetQuestion("first.example.", D.TypeDS))
			if err != nil || service.directUntil.Load() != nil || direct.calls.Load() != 1 ||
				slow.calls.Load() != 1 || refused.calls.Load() != 1 {
				t.Fatal("a timeout and a refusal started a cross-zone hold")
			}
		})
	}
}

func TestLFManagedTransportValidationHold(t *testing.T) {
	synctest.Test(t, func(t *testing.T) {
		primary, alternate := &lfSlowTransportClient{}, &lfSlowTransportClient{}
		direct := &lfRawTransportClient{}
		service := lfValidationService(primary, alternate, direct)
		start := time.Now()
		query := new(D.Msg).SetQuestion("first.example.", D.TypeDS)
		if _, err := service.ServeMsg(context.Background(), query); err != nil || time.Since(start) != time.Second ||
			primary.calls.Load() != 1 || alternate.calls.Load() != 1 || direct.calls.Load() != 1 {
			t.Fatal("both selectors must share a single second before encrypted fallback", err)
		}
		recovered := &lfRawTransportClient{}
		service.resolver = NewResolverFromClient(recovered)
		query.SetQuestion("second.example.", D.TypeDNSKEY)
		if _, err := service.ServeMsg(context.Background(), query); err != nil ||
			recovered.calls.Load() != 0 || direct.calls.Load() != 2 {
			t.Fatal("two timeouts did not protect cold validation during the outage")
		}
		query.SetQuestion("second.example.", D.TypeHTTPS)
		if _, err := service.ServeMsg(context.Background(), query); err != nil || recovered.calls.Load() != 1 {
			t.Fatal("validation fallback affected an application query")
		}
		time.Sleep(5 * time.Second)
		query.SetQuestion("third.example.", D.TypeDNSKEY)
		if _, err := service.ServeMsg(context.Background(), query); err != nil || recovered.calls.Load() != 2 ||
			direct.calls.Load() != 2 || service.directUntil.Load() != nil {
			t.Fatal("validation did not return to the recovered selector")
		}
	})
}

func TestLFManagedTransportValidationDeadlines(t *testing.T) {
	for _, budget := range []time.Duration{750 * time.Millisecond, 5 * time.Second} {
		synctest.Test(t, func(t *testing.T) {
			direct := &lfSlowTransportClient{}
			service := lfValidationService(&lfSlowTransportClient{}, &lfSlowTransportClient{}, direct)
			ctx := context.Background()
			if budget < time.Second {
				var cancel context.CancelFunc
				ctx, cancel = context.WithTimeout(ctx, budget)
				defer cancel()
			}
			start := time.Now()
			_, err := service.ServeMsg(ctx, new(D.Msg).SetQuestion("first.example.", D.TypeDS))
			if err == nil || time.Since(start) != budget {
				t.Fatal("validation did not respect its deadline", time.Since(start), err)
			}
			if budget < time.Second && (direct.calls.Load() != 0 || service.directUntil.Load() != nil) {
				t.Fatal("the caller's deadline caused a DIRECT fallback")
			}
		})
	}
}

func TestLFManagedTransportValidationMaterialClassification(t *testing.T) {
	for _, kind := range []uint16{D.TypeDS, D.TypeDNSKEY, D.TypeNSEC, D.TypeNSEC3, D.TypeRRSIG,
		D.TypeCDS, D.TypeCDNSKEY, D.TypeTA, D.TypeDLV} {
		if !lfValidationMaterial(D.Question{Name: "example.", Qtype: kind}) {
			t.Fatalf("DNSSEC material type %d was not classified", kind)
		}
	}
	if !lfValidationMaterial(D.Question{Name: "_ta-4f66-9728.", Qtype: D.TypeNULL}) {
		t.Fatal("RFC 5011 key-tag probe was not classified")
	}
	for _, kind := range []uint16{D.TypeA, D.TypeAAAA, D.TypeHTTPS, D.TypeCNAME, D.TypeTXT} {
		if lfValidationMaterial(D.Question{Name: "www.example.com.", Qtype: kind}) {
			t.Fatalf("application type %d was classified as DNSSEC material", kind)
		}
	}
}

func TestLFManagedTransportPreservesRawDNSSECAndFreshness(t *testing.T) {
	client := &lfRawTransportClient{address: "203.0.113.42"}
	r := NewResolverFromClient(client)
	request := new(D.Msg)
	request.SetQuestion("unsigned.example.", D.TypeA)
	// Seed the ordinary resolver cache without DNSSEC material.
	if _, err := r.ExchangeContext(context.Background(), request); err != nil {
		t.Fatal(err)
	}
	client.address = ""
	reply, err := (&lfTransportService{resolver: r}).ServeMsg(context.Background(), request)
	if err != nil || client.calls.Load() != 2 || len(reply.Answer) != 0 {
		t.Fatal("transport reused an ordinary cached answer", reply, err, client.calls.Load())
	}
	if !client.last.CheckingDisabled || client.last.IsEdns0() == nil || !client.last.IsEdns0().Do() {
		t.Fatal("local validator did not receive complete DNSSEC material", client.last)
	}
	if request.CheckingDisabled || request.IsEdns0() != nil {
		t.Fatal("transport mutated its caller's request")
	}
}

func TestLFManagedTransportRolesAndLifecycle(t *testing.T) {
	addresses := []string{}
	for attempt := 0; attempt < 2; attempt++ {
		listener, err := net.Listen("tcp", "127.0.0.1:0")
		if err != nil {
			t.Fatal(err)
		}
		addresses = append(addresses, listener.Addr().String())
		_ = listener.Close()
	}
	app := NewResolverFromClient(&lfRawTransportClient{address: "203.0.113.42"})
	bootstrap := NewResolverFromClient(&lfRawTransportClient{address: "203.0.113.43"})
	t.Cleanup(func() { _ = ReCreateManagedDNSTransports("", "", nil, nil, nil, Resolvers{}) })
	for attempt := 0; attempt < 2; attempt++ {
		if err := ReCreateManagedDNSTransports(addresses[0], addresses[1], nil, nil, &net.ListenConfig{},
			Resolvers{Resolver: app, ProxyResolver: bootstrap}); err != nil {
			t.Fatal(err)
		}
		for index, address := range addresses {
			for _, network := range []string{"tcp", "udp"} {
				request := new(D.Msg)
				request.SetQuestion("example.", D.TypeA)
				reply, _, err := (&D.Client{Net: network}).Exchange(request, address)
				if err != nil || len(reply.Answer) != 1 {
					t.Fatal(reply, err)
				}
				want := []string{"203.0.113.42", "203.0.113.43"}[index]
				if reply.Answer[0].(*D.A).A.String() != want {
					t.Fatal("resolver roles merged", reply)
				}
			}
		}
	}
	if err := ReCreateManagedDNSTransports("0.0.0.0:1057", addresses[1], nil, nil, &net.ListenConfig{},
		Resolvers{Resolver: app, ProxyResolver: bootstrap}); err == nil {
		t.Fatal("non-loopback transport listener accepted")
	}
}

func TestLFManagedApplicationUsesRemoteAlternateAfterFailure(t *testing.T) {
	primary := &lfRawTransportClient{rcode: D.RcodeServerFailure}
	alternate := &lfRawTransportClient{address: "203.0.113.8"}
	validation := &lfRawTransportClient{address: "203.0.113.9"}
	service := &lfTransportService{resolver: NewResolverFromClient(primary),
		alternate: NewResolverFromClient(alternate), validation: NewResolverFromClient(validation)}
	query := new(D.Msg)
	query.SetQuestion("foreign.example.", D.TypeA)
	reply, err := service.ServeMsg(context.Background(), query)
	if err != nil || len(reply.Answer) != 1 || alternate.calls.Load() != 1 || validation.calls.Load() != 0 {
		t.Fatal("foreign application fallback did not stay on the remote path", reply, err)
	}
	if service.alternateUntil.Load() != 0 {
		t.Fatal("one refused DNS answer must not change resolver preference")
	}
	domestic := &lfRawTransportClient{rcode: D.RcodeServerFailure}
	domains := trie.New[[]dnsClient]()
	if err := domains.Insert("domestic.example", []dnsClient{domestic}); err != nil {
		t.Fatal(err)
	}
	service.resolver.policy = []dnsPolicy{domainTriePolicy{domains}}
	query.SetQuestion("domestic.example.", D.TypeA)
	if _, err := service.ServeMsg(context.Background(), query); err == nil || domestic.calls.Load() != 1 ||
		alternate.calls.Load() != 1 || validation.calls.Load() != 0 {
		t.Fatal("explicit domain policy escaped its resolver")
	}
}

func TestLFManagedApplicationPrefersAnAlternateThatAnsweredAfterTimeout(t *testing.T) {
	primary := &lfSlowTransportClient{}
	alternate := &lfRawTransportClient{address: "203.0.113.8"}
	service := &lfTransportService{resolver: NewResolverFromClient(primary), alternate: NewResolverFromClient(alternate)}
	for _, name := range []string{"first.example.", "second.example."} {
		request := new(D.Msg).SetQuestion(name, D.TypeA)
		if reply, err := service.ServeMsg(context.Background(), request); err != nil || len(reply.Answer) != 1 {
			t.Fatal("alternate did not answer", reply, err)
		}
	}
	if primary.calls.Load() != 1 || alternate.calls.Load() != 2 {
		t.Fatalf("primary timeout was repeated: primary=%d alternate=%d", primary.calls.Load(), alternate.calls.Load())
	}
	recovered := &lfRawTransportClient{address: "203.0.113.9"}
	service.resolver = NewResolverFromClient(recovered)
	service.alternate = NewResolverFromClient(&lfRawTransportClient{rcode: D.RcodeServerFailure})
	if reply, err := service.ServeMsg(context.Background(), new(D.Msg).SetQuestion("third.example.", D.TypeA)); err != nil || len(reply.Answer) != 1 || recovered.calls.Load() != 1 || service.alternateUntil.Load() != 0 {
		t.Fatal("recovered primary was not tried after the alternate refused", reply, err)
	}
}
