// This command builds outbound adapters for one job without starting a core,
// opening listeners, or loading writable configuration.
package main

import (
	"bufio"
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
		Targets   []string         `json:"targets"`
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
		resolve := request.Direction == "resolve-speed" || request.Direction == "resolve-web"
		if !lfguard.Chain() && (request.Direction == "" || resolve || request.Direction == "web-delay" ||
			len(request.Streams) != 0 || request.Target != "" || len(request.Targets) != 0) {
			return fmt.Errorf("missing chain policy")
		}
		if resolve && len(request.Nodes) == 0 {
			ctx, cancel := context.WithTimeout(context.Background(), 4*time.Second)
			defer cancel()
			peer, err := lfguard.ResolveHopPeer(ctx, request.Direction == "resolve-web")
			if err != nil {
				return err
			}
			return json.NewEncoder(os.Stdout).Encode(peer)
		}
		if request.Direction == "delay" && len(request.Nodes) > 1 {
			n, width := len(request.Nodes), len(request.Resolvers)
			if n > 12 || width < 1 || width > 2 || request.Target != "" ||
				(len(request.Streams) != 0 && len(request.Streams) != n*width) ||
				(len(request.Targets) != 0 && (len(request.Targets) != n || len(request.Streams) == 0)) {
				return fmt.Errorf("invalid preview batch")
			}
			results := make([]lfguard.HopSession, n)
			var wg sync.WaitGroup
			for i := range request.Nodes {
				wg.Add(1)
				go func(i int) {
					defer wg.Done()
					var fds []uintptr
					var target string
					if len(request.Streams) != 0 {
						fds = request.Streams[i*width : (i+1)*width]
					}
					if len(request.Targets) != 0 {
						target = request.Targets[i]
						if target == "" {
							return
						}
					}
					if err := lfProbeHop(request.Nodes[i], fds, target, request.Resolvers, "delay", "", "batch", i, &results[i]); err != nil {
						results[i].Reason = "failed"
					}
				}(i)
			}
			wg.Wait()
			return json.NewEncoder(os.Stdout).Encode(results)
		}
		if len(request.Nodes) != 1 || len(request.Targets) != 0 {
			return fmt.Errorf("invalid chain observation")
		}
		return lfProbeHop(request.Nodes[0], request.Streams, request.Target, request.Resolvers, request.Direction, request.SpeedPeer, request.Sample, 0, nil)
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
func lfProbeHop(node map[string]any, fds []uintptr, target string, resolvers []string, direction, peer, sample string, index int, result *lfguard.HopSession) error {
	budget, count := 4*time.Second, 4+len(resolvers)
	sessionTimeout := lfguard.SingleSessionTimeout
	switch direction {
	case "web-delay":
		budget, count = 8*time.Second, 1
	case "download", "upload":
		budget, count = 20*time.Second, 1
		if peer == "" {
			if len(resolvers) < 1 || len(resolvers) > 2 {
				return fmt.Errorf("missing recovery resolver")
			}
			count += len(resolvers)
		}
	case "delay":
		if len(resolvers) < 1 || len(resolvers) > 2 {
			return fmt.Errorf("invalid managed delay targets")
		}
		count = len(resolvers)
		if result != nil {
			sessionTimeout = lfguard.BatchSessionTimeout
		}
		budget = sessionTimeout * time.Duration(count)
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
	node["name"] = fmt.Sprintf("lf-entry-%d", index)
	if target == "" && len(fds) != 0 {
		name := fmt.Sprintf("lf-chain-observer-%d", index)
		node["name"] = name
		lfguard.SetProbeStreams(name, streams)
	}
	proxy, err := adapter.ParseProxy(node)
	if err != nil {
		return err
	}
	if target == "" {
		if direction == "delay" {
			measurement := lfguard.MeasureHopSession(ctx, proxy, resolvers, sessionTimeout)
			if result != nil {
				*result = measurement
				return nil
			}
			return json.NewEncoder(os.Stdout).Encode(measurement)
		}
		if direction != "" {
			if peer == "" {
				return json.NewEncoder(os.Stdout).Encode(lfguard.MeasureRecoverySpeed(ctx, proxy, direction, sample))
			}
			ip, err := netip.ParseAddr(peer)
			if err != nil {
				return err
			}
			if direction == "web-delay" {
				return json.NewEncoder(os.Stdout).Encode(lfguard.MeasureHopWeb(ctx, proxy, ip))
			}
			return json.NewEncoder(os.Stdout).Encode(lfguard.MeasureHopSpeed(ctx, proxy, direction, ip))
		}
		result := lfguard.ObserveHop(ctx, proxy)
		// A responding trace site alone cannot prove that the new chain
		// can establish a TLS session to a managed DNS upstream.
		if len(fds) > 0 && result.Sample != nil {
			if lfguard.MeasureHopSession(ctx, proxy, resolvers, 1200*time.Millisecond).Delay > 0 {
				result.DNS = "ok"
			} else {
				result.DNS = "unavailable"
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
			defer local.Close()
			deadline, _ := ctx.Deadline()
			local.SetDeadline(deadline)
			// All approved TCP adapters speak first. Unused observation and
			// fallback streams must never open a connection via the entry.
			reader := bufio.NewReader(local)
			if _, err := reader.Peek(1); err != nil {
				return
			}
			remote, err := proxy.DialContext(ctx, &C.Metadata{NetWork: C.TCP, Type: C.INNER,
				DstIP: dst.Addr(), DstPort: dst.Port(), LFRuleDNS: true, LFDelay: true})
			if err != nil {
				return
			}
			defer remote.Close()
			remote.SetDeadline(deadline)
			go func() { io.Copy(remote, reader); remote.Close() }()
			io.Copy(local, remote)
		}()
	}
	wg.Wait()
	return nil
}
