package dns

import (
	"context"
	"fmt"
	"io"
	"net"
	"strconv"
	"strings"
	"sync"
	"sync/atomic"
	"time"

	"github.com/metacubex/mihomo/component/lfguard"
	C "github.com/metacubex/mihomo/constant"
	D "github.com/miekg/dns"
)

// Only the local validator may use these listeners. This service transports
// raw DNSSEC material; it never uses hosts, fake-IP or the validating frontend.
//
// The encrypted validation fallback lets Unbound validate domestic names
// when neither proxy can deliver the parent zone's DNSSEC records.
type lfTransportService struct {
	resolver       *Resolver
	validation     *Resolver
	alternate      *Resolver
	directUntil    atomic.Pointer[time.Time]
	alternateUntil atomic.Int64
}

const (
	lfValidationRemoteBudget   = time.Second
	lfValidationDirectHold     = 5 * time.Second
	lfTransportBudget          = 5 * time.Second
	lfApplicationLeafBudget    = 1500 * time.Millisecond
	lfApplicationAlternateHold = 10 * time.Second
)

var lfTransportStarted = time.Now()

func lfValidationMaterial(question D.Question) bool {
	switch question.Qtype {
	case D.TypeDS, D.TypeDNSKEY, D.TypeRRSIG, D.TypeNSEC, D.TypeNSEC3,
		D.TypeNSEC3PARAM, D.TypeCDS, D.TypeCDNSKEY, D.TypeTA, D.TypeDLV:
		return true
	case D.TypeNULL:
		return strings.HasPrefix(strings.ToLower(question.Name), "_ta-")
	}
	return false
}

func lfUsableValidationReply(reply *D.Msg) bool {
	return reply != nil && !reply.Truncated &&
		reply.Rcode != D.RcodeServerFailure && reply.Rcode != D.RcodeRefused
}

// Both selectors share one deadline. A negative transport result for one
// question cannot establish an outage affecting other zones.
func (s *lfTransportService) remoteValidation(ctx context.Context, query *D.Msg) (reply *D.Msg, bothTimedOut bool) {
	remote, cancel := context.WithTimeout(ctx, lfValidationRemoteBudget)
	defer cancel()
	exchange := func(r *Resolver) *D.Msg {
		if remote.Err() != nil {
			return nil
		}
		answer, _, err := batchExchange(remote, r.main, query.Copy())
		if err != nil || !lfUsableValidationReply(answer) {
			return nil
		}
		return answer
	}
	if s.alternate == nil {
		return exchange(s.resolver), false
	}

	// Each attempt can finish after the other has won.
	replies := make(chan *D.Msg, 2)
	probe := func(r *Resolver) {
		answer := exchange(r)
		if remote.Err() == nil {
			replies <- answer
		}
	}
	go probe(s.resolver)
	pending := 1
	alternate := s.alternate
	timer := time.NewTimer(lfValidationRemoteBudget / 2)
	defer timer.Stop()
	for pending > 0 {
		select {
		case answer := <-replies:
			if answer != nil {
				return answer, false
			}
			pending--
		case <-timer.C:
		case <-remote.Done():
			return nil, pending == 2 && ctx.Err() == nil
		}
		// Start the alternate immediately on failure, or halfway through
		// the budget while a slow primary can still win.
		if alternate != nil && remote.Err() == nil {
			go probe(alternate)
			pending++
			alternate = nil
		}
	}
	return nil, false
}

func (s *lfTransportService) ServeMsg(ctx context.Context, request *D.Msg) (*D.Msg, error) {
	if len(request.Question) != 1 {
		return new(D.Msg).SetRcode(request, D.RcodeFormatError), nil
	}
	if lfguard.IsPrivateSplitName(request.Question[0].Name) {
		if reply := lfBlockedReply(request); reply != nil {
			return reply, nil
		}
		if reply, matched := lfguard.ExchangePrivateSplit(ctx, request); matched {
			return reply, nil
		}
	}
	query := request.Copy()
	query.CheckingDisabled = true
	if query.IsEdns0() == nil {
		query.SetEdns0(1232, true)
	} else {
		query.IsEdns0().SetDo()
	}
	ctx, cancel := context.WithTimeout(ctx, lfTransportBudget)
	defer cancel()
	// Unbound owns caching. Send raw requests with the caller's deadline
	// instead of joining a longer-lived resolver singleflight.
	exchange := func(ctx context.Context, clients []dnsClient) (*D.Msg, error) {
		reply, _, err := batchExchange(ctx, clients, query)
		return reply, err
	}
	// Explicit policies (including geosite:cn) own all their record types.
	if matched := s.resolver.matchPolicy(query); len(matched) != 0 {
		return exchange(ctx, matched)
	}
	clients := s.resolver.main
	material := lfValidationMaterial(request.Question[0])
	if s.validation != nil && material {
		until := s.directUntil.Load()
		if until == nil || !time.Now().Before(*until) {
			reply, bothTimedOut := s.remoteValidation(ctx, query)
			if reply != nil {
				s.directUntil.Store(nil)
				return reply, nil
			}
			if bothTimedOut {
				next := time.Now().Add(lfValidationDirectHold)
				s.directUntil.CompareAndSwap(until, &next)
			}
		}
		if err := ctx.Err(); err != nil {
			return nil, err
		}
		return exchange(ctx, s.validation.main)
	}
	if s.alternate != nil {
		until := s.alternateUntil.Load()
		if !material && time.Since(lfTransportStarted).Nanoseconds() < until {
			attempt, stop := context.WithTimeout(ctx, lfTransportBudget-lfApplicationLeafBudget)
			reply, err := exchange(attempt, s.alternate.main)
			stop()
			if err == nil && lfUsableValidationReply(reply) {
				return reply, nil
			}
			s.alternateUntil.CompareAndSwap(until, 0)
			return exchange(ctx, clients)
		}
		attempt, stop := context.WithTimeout(ctx, lfApplicationLeafBudget)
		reply, err := exchange(attempt, clients)
		timedOut := attempt.Err() == context.DeadlineExceeded
		stop()
		if err == nil && lfUsableValidationReply(reply) {
			return reply, nil
		}
		reply, err = exchange(ctx, s.alternate.main)
		// A refusal can be specific to the requested name. Prefer the
		// alternate only after a primary timeout and a usable reply.
		if !material && timedOut && ctx.Err() == nil && err == nil && lfUsableValidationReply(reply) {
			s.alternateUntil.CompareAndSwap(until, (time.Since(lfTransportStarted) + lfApplicationAlternateHold).Nanoseconds())
		}
		return reply, err
	}
	// Unbound owns freshness and validation. Reusing a Mihomo cache entry
	// fetched without DO, or its stale-cache policy, would change that contract.
	return exchange(ctx, clients)
}

var lfTransportServers struct {
	sync.Mutex
	servers   []*D.Server
	listeners []io.Closer
}

type ManagedDNSRole struct {
	Address  string
	Resolver *Resolver
}

func ReCreateManagedDNSTransports(application, bootstrap string, validation, alternate *Resolver,
	lc C.InboundListenConfig, resolvers Resolvers, extra ...ManagedDNSRole) error {
	lfTransportServers.Lock()
	defer lfTransportServers.Unlock()
	closeAll := func() {
		for _, server := range lfTransportServers.servers {
			_ = server.Shutdown()
		}
		for _, listener := range lfTransportServers.listeners {
			_ = listener.Close()
		}
		lfTransportServers.servers = nil
		lfTransportServers.listeners = nil
	}
	closeAll()
	if application == "" && bootstrap == "" {
		return nil
	}
	type transportRole struct {
		address    string
		resolver   *Resolver
		validation *Resolver
		alternate  *Resolver
	}
	roles := []transportRole{{application, resolvers.Resolver, validation, alternate}, {bootstrap, resolvers.ProxyResolver, nil, nil}}
	for _, additional := range extra {
		roles = append(roles, transportRole{address: additional.Address, resolver: additional.Resolver})
	}
	for _, role := range roles {
		host, port, err := net.SplitHostPort(role.address)
		number, portErr := strconv.Atoi(port)
		if err != nil || portErr != nil || host != "127.0.0.1" || number < 1024 || number > 65535 || role.resolver == nil || lc == nil {
			closeAll()
			return fmt.Errorf("managed DNS transport requires private loopback high ports and resolvers")
		}
		listener, err := lc.Listen(context.Background(), "tcp", role.address)
		if err != nil {
			closeAll()
			return err
		}
		packet, err := lc.ListenPacket(context.Background(), "udp", role.address)
		if err != nil {
			_ = listener.Close()
			closeAll()
			return err
		}
		service := &Server{service: &lfTransportService{resolver: role.resolver, validation: role.validation, alternate: role.alternate}}
		lfTransportServers.listeners = append(lfTransportServers.listeners, listener, packet)
		servers := []*D.Server{
			{Listener: listener, Handler: service.TCPHandler()},
			{PacketConn: packet, Handler: service.UDPHandler()},
		}
		for _, server := range servers {
			started, failed := make(chan struct{}), make(chan error, 1)
			server.NotifyStartedFunc = func() { close(started) }
			lfTransportServers.servers = append(lfTransportServers.servers, server)
			go func() { failed <- server.ActivateAndServe() }()
			select {
			case <-started:
			case err := <-failed:
				closeAll()
				return fmt.Errorf("managed DNS transport start: %v", err)
			case <-time.After(2 * time.Second):
				closeAll()
				return fmt.Errorf("managed DNS transport start timed out")
			}
		}
	}
	return nil
}
