// This command builds outbound adapters for one job without starting a core,
// opening listeners, or loading writable configuration.
package main

import (
	"context"
	"encoding/json"
	"fmt"
	"io"
	"os"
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
	}
	if err := json.NewDecoder(io.LimitReader(os.Stdin, 64<<20)).Decode(&request); err != nil {
		return err
	}
	if err := lfguard.Configure(request.Policy); err != nil {
		return err
	}
	if !lfguard.SingleEgress() || !lfguard.ManagedDelay() {
		return fmt.Errorf("fixed-exit probing requires a managed policy")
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
