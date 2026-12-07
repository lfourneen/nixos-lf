package lfguard

import (
	"context"
	"encoding/binary"
	"fmt"
	"io"
	"net"
	"strings"
	"time"

	D "github.com/miekg/dns"
	"golang.org/x/sys/unix"
)

const privateSplitSocket = "/run/dns-private-split/resolver.sock"

func (p *policy) privateSplitName(host string) bool {
	host = D.Fqdn(strings.ToLower(host))
	for _, suffix := range p.PrivateSplitSuffixes {
		if D.IsSubDomain(D.Fqdn(suffix), host) {
			return true
		}
	}
	return false
}

func IsPrivateSplitName(host string) bool {
	p := current.Load()
	return p != nil && p.privateSplitName(host)
}

// Match before hosts, fake-IP, caches and every upstream selection, including
// raw DNSSEC transport. A matched question never falls back to public DNS.
func ExchangePrivateSplit(ctx context.Context, request *D.Msg) (*D.Msg, bool) {
	return exchangePrivateSplit(ctx, current.Load(), request)
}

func exchangePrivateSplit(ctx context.Context, p *policy, request *D.Msg) (*D.Msg, bool) {
	if p == nil {
		return nil, false
	}
	for _, question := range request.Question {
		if !p.privateSplitName(question.Name) {
			continue
		}
		if p.ProxyOnly || p.SingleEgress || p.PrivateSplitGatewayUID == 0 ||
			len(request.Question) != 1 || question.Qclass != D.ClassINET {
			return new(D.Msg).SetRcode(request, D.RcodeRefused), true
		}
		reply, err := privateSplitQuery(ctx, request, p.PrivateSplitGatewayUID)
		if err != nil {
			return new(D.Msg).SetRcode(request, D.RcodeServerFailure), true
		}
		return reply, true
	}
	return nil, false
}

func checkPrivateSplit(p *policy) error {
	if len(p.PrivateSplitSuffixes) > 64 || len(p.PrivateSplitSuffixes) != 0 && p.PrivateSplitGatewayUID == 0 {
		return fmt.Errorf("invalid private split DNS gateway")
	}
	for _, name := range p.PrivateSplitSuffixes {
		if !validDomain(name) || !strings.Contains(name, ".") || name == "ts.net" || strings.HasSuffix(name, ".ts.net") {
			return fmt.Errorf("invalid private split DNS suffix")
		}
	}
	return nil
}

func privateSplitQuery(ctx context.Context, request *D.Msg, uid uint32) (*D.Msg, error) {
	ctx, cancel := context.WithTimeout(ctx, 4*time.Second)
	defer cancel()
	dialer := net.Dialer{}
	conn, err := dialer.DialContext(ctx, "unix", privateSplitSocket)
	if err != nil {
		return nil, err
	}
	defer conn.Close()
	stop := context.AfterFunc(ctx, func() { _ = conn.Close() })
	defer stop()
	deadline, _ := ctx.Deadline()
	if err := conn.SetDeadline(deadline); err != nil {
		return nil, err
	}
	raw, err := conn.(*net.UnixConn).SyscallConn()
	if err != nil {
		return nil, err
	}
	var peer *unix.Ucred
	var peerErr error
	if err := raw.Control(func(fd uintptr) {
		peer, peerErr = unix.GetsockoptUcred(int(fd), unix.SOL_SOCKET, unix.SO_PEERCRED)
	}); err != nil || peerErr != nil || peer == nil || peer.Uid != uid {
		return nil, fmt.Errorf("untrusted private split DNS gateway")
	}
	packet, err := request.Pack()
	if err != nil || len(packet) > 4096 {
		return nil, fmt.Errorf("invalid private split DNS request")
	}
	if _, err := conn.Write(binary.BigEndian.AppendUint16(nil, uint16(len(packet)))); err != nil {
		return nil, err
	}
	if _, err := conn.Write(packet); err != nil {
		return nil, err
	}
	var size uint16
	if err := binary.Read(conn, binary.BigEndian, &size); err != nil {
		return nil, err
	}
	response := make([]byte, size)
	if _, err := io.ReadFull(conn, response); err != nil {
		return nil, err
	}
	reply := new(D.Msg)
	if err := reply.Unpack(response); err != nil {
		return nil, err
	}
	if !reply.Response || reply.Id != request.Id || len(reply.Question) != 1 || reply.Question[0] != request.Question[0] {
		return nil, fmt.Errorf("private split DNS response mismatch")
	}
	return reply, nil
}
