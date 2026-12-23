// This command builds outbound adapters for one job without starting a core,
// opening listeners, or loading writable configuration.
package main

import (
	"context"
	"encoding/json"
	"fmt"
	"io"
	"net"
	"net/netip"
	"os"
	"sync"
	"time"

	"github.com/metacubex/mihomo/adapter"
	"github.com/metacubex/mihomo/component/lfguard"
	C "github.com/metacubex/mihomo/constant"
)

func lfProbeExits() error {
	var request struct {
		Nodes     []map[string]any `json:"nodes"`
		Policy    map[string]any   `json:"policy"`
		Direction string           `json:"direction"`
		Sample    string           `json:"sample"`
		Hop       bool             `json:"hop"`
		Streams   []uintptr        `json:"streams"`
		Target    string           `json:"target"`
		Resolvers []string         `json:"resolvers"`
		SpeedPeer string           `json:"speed_peer"`
		CancelFD  uintptr          `json:"cancel_fd"`
	}
	if err := json.NewDecoder(io.LimitReader(os.Stdin, 64<<20)).Decode(&request); err != nil {
		return err
	}
	if request.CancelFD > 2 {
		// This command owns exactly one measurement. A cancelled or dead
		// coordinator closes its pipe, including during a blocked dial.
		stop := os.NewFile(request.CancelFD, "measurement lifetime")
		go func() {
			var b [1]byte
			stop.Read(b[:])
			os.Exit(0)
		}()
	}
	if err := lfguard.Configure(request.Policy, request.Resolvers...); err != nil {
		return err
	}
	if !lfguard.SingleEgress() || !lfguard.ManagedDelay() {
		return fmt.Errorf("fixed-exit probing requires a managed policy")
	}
	if request.Hop {
		if !lfguard.Chain() {
			return fmt.Errorf("missing chain policy")
		}
		if request.Direction == "resolve-speed" && len(request.Nodes) == 0 {
			ctx, cancel := context.WithTimeout(context.Background(), 4*time.Second)
			defer cancel()
			peer, err := lfguard.SpeedPeer(ctx)
			if err != nil {
				return err
			}
			return json.NewEncoder(os.Stdout).Encode(peer)
		}
		if len(request.Nodes) != 1 {
			return fmt.Errorf("invalid chain observation")
		}
		return lfProbeHop(request.Nodes[0], request.Streams, request.Target, request.Resolvers, request.Direction, request.SpeedPeer)
	}
	proxies := make([]C.Proxy, 0, len(request.Nodes))
	for _, node := range request.Nodes {
		switch node["type"] {
		case "ss", "vmess", "vless", "trojan", "hysteria2", "tuic", "http", "socks5", "anytls":
			if proxy, err := adapter.ParseProxy(node); err == nil {
				proxies = append(proxies, proxy)
			}
		}
	}
	if request.Direction != "" {
		if len(request.Nodes) != 1 || len(proxies) != 1 {
			return fmt.Errorf("speed test requires one approved exit")
		}
		result := lfguard.MeasureSpeed(context.Background(), proxies[0], request.Direction, request.Sample)
		return json.NewEncoder(os.Stdout).Encode(result)
	}
	adapter.UnifiedDelay.Store(true)
	ctx, cancel := lfguard.ScheduledDelay(lfguard.WithInteractiveDelay(context.Background()), 4500*time.Millisecond)
	defer cancel()
	delays := lfguard.TestDelayBatch(ctx, proxies, lfguard.DelayTarget(), nil)
	return json.NewEncoder(os.Stdout).Encode(delays)
}

// For an exit observation the coordinator starts one helper per namespace.
// Only the entry helper can dial the physical network. Each inherited stream
// can carry a single connection from the exit helper to one approved endpoint.
func lfProbeHop(node map[string]any, fds []uintptr, target string, resolvers []string, direction, peer string) error {
	budget, count := 4*time.Second, 4+len(resolvers)
	switch direction {
	case "download", "upload":
		budget, count = 20*time.Second, 1
	case "delay":
		count = 1
	case "":
	default:
		return fmt.Errorf("invalid measurement")
	}
	ctx, cancel := context.WithTimeout(context.Background(), budget)
	defer cancel()
	streams := make(chan net.Conn, count)
	if len(fds) != cap(streams) && (len(fds) != 0 || target != "" || (direction == "" && len(resolvers) != 0)) {
		return fmt.Errorf("invalid probe stream count")
	}
	for _, fd := range fds {
		file := os.NewFile(fd, "probe")
		conn, err := net.FileConn(file)
		file.Close()
		if err != nil {
			return err
		}
		defer conn.Close()
		streams <- conn
	}
	node["name"] = "lf-entry"
	if target == "" && len(fds) != 0 {
		node["name"] = "lf-chain-observer"
		lfguard.SetProbeStreams(streams)
	}
	proxy, err := adapter.ParseProxy(node)
	if err != nil {
		return err
	}
	if target == "" {
		if direction == "delay" {
			if len(resolvers) != 1 {
				return fmt.Errorf("expected one managed delay target")
			}
			check, ok := lfguard.WithSessionCheck(ctx, resolvers[0])
			if !ok {
				return fmt.Errorf("invalid managed delay target")
			}
			start := time.Now()
			if _, err := proxy.URLTest(check, resolvers[0], nil); err != nil {
				return json.NewEncoder(os.Stdout).Encode(map[string]any{"delay": nil})
			}
			elapsed := (time.Since(start) + time.Millisecond - 1).Milliseconds()
			return json.NewEncoder(os.Stdout).Encode(map[string]int64{"delay": elapsed})
		}
		if direction != "" {
			ip, err := netip.ParseAddr(peer)
			if err != nil {
				return err
			}
			return json.NewEncoder(os.Stdout).Encode(lfguard.MeasureHopSpeed(ctx, proxy, direction, ip))
		}
		result := lfguard.ObserveHop(ctx, proxy)
		// A responding trace site alone cannot prove that the new chain
		// can establish a TLS session to a managed DNS upstream.
		if len(fds) > 0 && result.Sample != nil {
			result.DNS = "unavailable"
			for _, resolver := range resolvers {
				check, ok := lfguard.WithSessionCheck(ctx, resolver)
				if !ok {
					continue
				}
				attempt, stop := context.WithTimeout(check, 1200*time.Millisecond)
				_, err := proxy.URLTest(attempt, resolver, nil)
				stop()
				if err == nil {
					result.DNS = "ok"
					break
				}
			}
			if result.DNS != "ok" {
				result.Sample = nil
			}
		}
		return json.NewEncoder(os.Stdout).Encode(result)
	}
	dst, err := netip.ParseAddrPort(target)
	if err != nil || !dst.Addr().IsGlobalUnicast() || dst.Addr().IsPrivate() || dst.Port() == 0 {
		return fmt.Errorf("invalid observation peer")
	}
	var wg sync.WaitGroup
	for range fds {
		local := <-streams
		wg.Add(1)
		go func() {
			defer wg.Done()
			remote, err := proxy.DialContext(ctx, &C.Metadata{NetWork: C.TCP, Type: C.INNER,
				DstIP: dst.Addr(), DstPort: dst.Port(), LFRuleDNS: true, LFDelay: true})
			if err != nil {
				local.Close()
				return
			}
			defer remote.Close()
			defer local.Close()
			deadline, _ := ctx.Deadline()
			local.SetDeadline(deadline)
			remote.SetDeadline(deadline)
			go func() { io.Copy(remote, local); remote.Close() }()
			io.Copy(local, remote)
		}()
	}
	wg.Wait()
	return nil
}
