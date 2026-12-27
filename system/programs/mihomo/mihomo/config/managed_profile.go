package config

// Applied at the final RawConfig parser, after every GUI/profile extension.
// No subscriptions, credentials or destinations are included in the policy ID.
import (
	"bytes"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"fmt"
	"net/netip"
	"os"
	"reflect"
	"sort"
	"strings"

	"github.com/metacubex/mihomo/component/lfguard"
	T "github.com/metacubex/mihomo/tunnel"
)

func lfManagedPolicy() (map[string]any, string, error) {
	path := os.Getenv("LF_MANAGED_PROXY_POLICY")
	if path == "" {
		return nil, "", nil
	}
	data, err := os.ReadFile(path)
	if err != nil {
		return nil, "", err
	}
	// The Nix-side expected digest covers the JSON text itself; tolerate any
	// trailing newline a store writer may add without changing the contract.
	data = bytes.TrimSpace(data)
	var policy map[string]any
	if err = json.Unmarshal(data, &policy); err != nil {
		return nil, "", err
	}
	if policy == nil {
		return nil, "", fmt.Errorf("managed proxy policy is empty")
	}
	digest := sha256.Sum256(data)
	return policy, hex.EncodeToString(digest[:]), nil
}

func lfValue(document map[string]any, path string) (any, bool) {
	var value any = document
	for _, key := range strings.Split(path, ".") {
		object, ok := value.(map[string]any)
		if !ok {
			return nil, false
		}
		value, ok = object[key]
		if !ok {
			return nil, false
		}
	}
	return value, true
}

func lfCanonical(value any) any {
	switch v := value.(type) {
	case []any:
		values := make([]string, len(v))
		for i, item := range v {
			data, _ := json.Marshal(lfCanonical(item))
			values[i] = string(data)
		}
		sort.Strings(values)
		return values
	case map[string]any:
		values := map[string]any{}
		for key, item := range v {
			values[key] = lfCanonical(item)
		}
		return values
	}
	return value
}

func lfValidate(document map[string]any, partial bool) (string, error) {
	policy, id, err := lfManagedPolicy()
	if err != nil || policy == nil {
		return id, err
	}
	for path, expected := range policy {
		actual, exists := lfValue(document, path)
		// The host binds the WireGuard transport to the policy digest.
		if path == "lf-ip-tunnel" {
			if exists {
				return "", fmt.Errorf("managed proxy configuration rejects %s", path)
			}
			continue
		}
		if path == "tun.stack" {
			if text, ok := actual.(string); ok {
				actual = strings.ToLower(text)
			}
		}
		if !exists && partial {
			continue
		}
		// omitempty/nil represent the same disabled value for optional fields.
		if !exists || actual == nil {
			switch v := expected.(type) {
			case []any:
				if len(v) == 0 {
					continue
				}
			case string:
				if v == "" {
					continue
				}
			case bool:
				if !v {
					continue
				}
			case map[string]any:
				if len(v) == 0 {
					continue
				}
			}
		}
		if !reflect.DeepEqual(lfCanonical(actual), lfCanonical(expected)) {
			return "", fmt.Errorf("managed proxy policy rejects %s", path)
		}
	}
	return id, nil
}

func lfValidateRaw(raw *RawConfig) (string, error) {
	if err := lfManagedProfileDefaults(raw); err != nil {
		return "", err
	}
	if err := lfValidateRuleInvariants(raw); err != nil {
		return "", err
	}
	if err := lfValidateChain(raw); err != nil {
		return "", err
	}
	if err := lfValidateSingleEgress(raw); err != nil {
		return "", err
	}
	data, err := json.Marshal(raw)
	if err != nil {
		return "", err
	}
	var document map[string]any
	if err = json.Unmarshal(data, &document); err != nil {
		return "", err
	}
	if err := lfValidateSubscription(document, raw.LFPrivateTargets); err != nil {
		return "", err
	}
	id, err := lfValidate(document, false)
	if err == nil {
		var targets []string
		if dns, ok := raw.LFDNSTransport["dns"].(map[string]any); ok && id != "" {
			// Decode both YAML sequences and the root policy's JSON sequences.
			data, _ := json.Marshal(dns["nameserver"])
			var upstreams []string
			if json.Unmarshal(data, &upstreams) == nil {
				for _, upstream := range upstreams {
					if target, group, ok := strings.Cut(upstream, "#"); ok && group == "lf-dns" {
						targets = append(targets, target)
					}
				}
			}
		}
		err = lfguard.Configure(raw.LFPrivateTargets, targets...)
	}
	if err == nil && id != "" {
		lfApplyDelayProfile(raw)
	}
	return id, err
}

// A chain has one fixed selector for each inlet, no dynamic membership
// and no subscription-supplied intermediate proxies.
func lfValidateChain(raw *RawConfig) error {
	if raw.LFPrivateTargets["chain"] != true {
		return nil
	}
	refuse := func() error { return fmt.Errorf("invalid managed chain projection") }
	if raw.LFPrivateTargets["single-egress"] == true || len(raw.ProxyProvider) != 0 ||
		len(raw.Proxy) < 1 || len(raw.Proxy) > 2 || len(raw.ProxyGroup) != 2 || len(raw.Rule) < 3 ||
		raw.Rule[0] != "IN-NAME,lf-identity,lf-identity-remote" || raw.Rule[1] != "IN-NAME,lf-strict,lf-remote" {
		return refuse()
	}
	if raw.LFPrivateTargets["proxy-only"] == true && (len(raw.Rule) != 3 || raw.Rule[2] != "MATCH,lf-remote") {
		return refuse()
	}
	names := []string{"lf-exit", "lf-identity-exit"}
	for i, node := range raw.Proxy {
		server, _ := node["server"].(string)
		ip, err := netip.ParseAddr(server)
		if node["name"] != names[i] || err != nil || !ip.IsGlobalUnicast() || ip.IsPrivate() || ip.Is4In6() {
			return refuse()
		}
		switch node["type"] {
		case "ss", "vmess", "vless", "trojan", "http", "socks5", "anytls":
		default:
			return refuse()
		}
		for _, key := range []string{"dialer-proxy", "plugin", "interface-name", "routing-mark", "ports", "hop-interval", "lf-node-alternates"} {
			if _, exists := node[key]; exists {
				return refuse()
			}
		}
	}
	for i, group := range raw.ProxyGroup {
		encoded, err := json.Marshal(group["proxies"])
		leaf := names[0]
		if i == 1 && len(raw.Proxy) == 2 {
			leaf = names[1]
		}
		want, _ := json.Marshal([]string{leaf})
		if err != nil || !bytes.Equal(encoded, want) || len(group) != 3 || group["type"] != "select" ||
			group["name"] != []string{"lf-remote", "lf-identity-remote"}[i] {
			return refuse()
		}
	}
	return nil
}

// A strict snapshot has one immutable remote leaf. Selection changes require
// a new root transaction, which also closes TCP streams and UDP associations.
func lfValidateSingleEgress(raw *RawConfig) error {
	if raw.LFPrivateTargets["single-egress"] != true {
		return nil
	}
	refuse := func() error { return fmt.Errorf("managed single egress requires one fixed remote leaf") }
	if raw.LFPrivateTargets["proxy-only"] != true || len(raw.Proxy) != 1 || len(raw.ProxyGroup) != 1 || len(raw.ProxyProvider) != 0 {
		return refuse()
	}
	if relay, _ := raw.LFPrivateTargets["wireguard-relay"].(map[string]any); relay != nil {
		policy, _, err := lfManagedPolicy()
		if err != nil {
			return err
		}
		tunnel, _ := policy["lf-ip-tunnel"].(map[string]any)
		if tunnel == nil || !reflect.DeepEqual(relay["address"], tunnel["relayAddress"]) ||
			!reflect.DeepEqual(relay["port"], tunnel["relayPort"]) {
			return refuse()
		}
	}
	node := raw.Proxy[0]
	name, _ := node["name"].(string)
	server, _ := node["server"].(string)
	ip, err := netip.ParseAddr(server)
	if err != nil || !ip.IsGlobalUnicast() || ip.IsPrivate() || name == "" {
		return refuse()
	}
	switch node["type"] {
	case "ss", "vmess", "vless", "trojan", "hysteria2", "tuic", "http", "socks5":
	case "anytls":
		// AnyTLS defaults to TCP-only in Mihomo; the fixed exit carries
		// native UDP, so require an explicit UDP declaration.
		udp, _ := node["udp"].(bool)
		if !udp {
			return refuse()
		}
	default:
		return refuse()
	}
	for _, key := range []string{"dialer-proxy", "ports", "hop-interval", "plugin", "interface-name", "routing-mark"} {
		if value, exists := node[key]; exists && value != nil && value != "" {
			return refuse()
		}
	}
	group := raw.ProxyGroup[0]
	encoded, err := json.Marshal(group["proxies"])
	want, _ := json.Marshal([]string{name})
	if err != nil || len(group) != 3 || !bytes.Equal(encoded, want) || group["name"] != "lf-remote" || group["type"] != "select" {
		return refuse()
	}
	if !reflect.DeepEqual(raw.Rule, []string{"IN-NAME,lf-strict,lf-remote", "MATCH,lf-remote"}) {
		return refuse()
	}
	return nil
}

// lfValidateRuleInvariants rejects only the rule that would bypass the proxy
// for every destination. Rule lists are otherwise user-authoritative and are
// authorized by clash-on; this gate makes an accidental or malicious
// "send everything direct" profile fail at startup instead of silently
// disabling the proxy while the TUN still carries every flow.
func lfValidateRuleInvariants(raw *RawConfig) error {
	policy, _, err := lfManagedPolicy()
	if err != nil {
		return err
	}
	if policy == nil {
		// Development and fixture builds run without the managed policy; the
		// invariant belongs to the managed deployment only.
		return nil
	}
	for _, rule := range raw.Rule {
		fields := strings.Split(rule, ",")
		if len(fields) < 2 {
			continue
		}
		kind := strings.ToUpper(strings.TrimSpace(fields[0]))
		if kind != "MATCH" && kind != "FINAL" {
			continue
		}
		if strings.EqualFold(strings.TrimSpace(fields[1]), "DIRECT") {
			return fmt.Errorf("managed proxy policy rejects an unconditional DIRECT rule")
		}
	}
	return nil
}

// Apply system-owned dialing, mode, and TUN settings before validation.
func lfApplySystemControls(raw *RawConfig, policy map[string]any) error {
	if len(policy) == 0 {
		return fmt.Errorf("managed proxy policy is empty")
	}
	raw.Mode = T.Rule
	if enabled, ok := policy["tcp-concurrent"].(bool); ok {
		raw.TCPConcurrent = enabled
	}
	if name, ok := policy["interface-name"].(string); ok {
		raw.Interface = name
	}
	defaults, err := UnmarshalRawConfig(nil)
	if err != nil {
		return err
	}
	enforced := defaults.Tun
	tun := map[string]any{}
	for key, value := range policy {
		if strings.HasPrefix(key, "tun.") {
			tun[strings.TrimPrefix(key, "tun.")] = value
		}
	}
	data, err := json.Marshal(tun)
	if err != nil {
		return err
	}
	if err := json.Unmarshal(data, &enforced); err != nil {
		return err
	}
	raw.Tun = enforced
	return nil
}

// Apply system-owned settings before validating a complete configuration.
func lfManagedProfileDefaults(raw *RawConfig) error {
	policy, _, err := lfManagedPolicy()
	if err != nil || policy == nil {
		return err
	}
	if err := lfApplySystemControls(raw, policy); err != nil {
		return err
	}
	// This transport is wholly root-owned, including across cached profiles.
	raw.LFDNSTransport, _ = policy["lf-dns-transport"].(map[string]any)
	if value, ok := policy["profile.store-selected"].(bool); ok {
		raw.Profile.StoreSelected = value
	}
	if value, ok := policy["profile.store-fake-ip"].(bool); ok {
		raw.Profile.StoreFakeIP = value
	}
	if value, ok := policy["geodata-mode"].(bool); ok {
		raw.GeodataMode = value
	}
	// Inject the managed listeners only when the profile supplies none.
	if len(raw.Listeners) == 0 {
		if value, ok := policy["listeners"]; ok {
			encoded, err := json.Marshal(value)
			if err != nil {
				return err
			}
			if err = json.Unmarshal(encoded, &raw.Listeners); err != nil {
				return err
			}
		}
	}
	// JSON numbers arrive as floats. Restore exact integer ports so Mihomo's
	// listener parser sees the same values as in YAML and checks their range.
	for _, listener := range raw.Listeners {
		port := reflect.ValueOf(listener["port"])
		if port.Kind() == reflect.Float64 || port.Kind() == reflect.Float32 {
			if n := port.Float(); n == float64(int(n)) {
				listener["port"] = int(n)
			}
		}
	}
	if value, ok := policy["geo-auto-update"].(bool); ok {
		raw.GeoAutoUpdate = value
	}
	if value, ok := policy["lf-private-targets"].(map[string]any); ok {
		raw.LFPrivateTargets = value
	}
	if enabled, ok := policy["dns.ipv6"].(bool); ok {
		raw.DNS.IPv6 = enabled
	}
	if disable, ok := policy["dns.fake-ip-disable-mapping"].(bool); ok {
		raw.DNS.FakeIPDisableMapping = disable
	}
	if enabled, ok := policy["sniffer.enable"].(bool); ok {
		// The strict system policy owns sniffing, including cached profiles.
		raw.Sniffer.Enable = enabled
	}
	return lfApplyLocalDNSSEC(raw, policy)
}

// When local validation is enabled, replace only the exact upstream DNS
// settings declared by the system. Other resolver maps must pass validation.
func lfApplyLocalDNSSEC(raw *RawConfig, policy map[string]any) error {
	targets, _ := policy["lf-private-targets"].(map[string]any)
	if endpoint, _ := targets["local-dnssec"].(string); endpoint == "" {
		return nil
	}
	previous, _ := targets["previous-dns"].(map[string]any)
	data, err := json.Marshal(raw.DNS)
	if err != nil {
		return err
	}
	var actual map[string]any
	if err = json.Unmarshal(data, &actual); err != nil {
		return err
	}
	upgrade := map[string]any{}
	for key, legacy := range previous {
		expected, pinned := policy["dns."+key]
		if !pinned {
			continue
		}
		if reflect.DeepEqual(lfCanonical(actual[key]), lfCanonical(legacy)) {
			upgrade[key] = expected
		}
	}
	data, err = json.Marshal(upgrade)
	if err != nil {
		return err
	}
	if _, changed := upgrade["nameserver-policy"]; changed {
		raw.DNS.NameServerPolicy = nil
	}
	return json.Unmarshal(data, &raw.DNS)
}

// Validate PATCH before the controller can create or change any listeners.
func ValidateManagedPatch(document map[string]any) error {
	// The upstream tun PATCH schema uses a non-pointer bool for enable: an
	// omitted enable in a supplied tun object means false, not "unchanged".
	if tun, ok := document["tun"].(map[string]any); ok {
		if _, exists := tun["enable"]; !exists {
			tun["enable"] = false
		}
	}
	_, err := lfValidate(document, true)
	return err
}

func ManagedPolicyID() string {
	_, id, err := lfManagedPolicy()
	if err != nil {
		return ""
	}
	return id
}

// Only unbound grants can follow a name from a mutable provider.
func lfValidateSubscription(document, targets map[string]any) error {
	providers, _ := document["proxy-providers"].(map[string]any)
	mode, _ := targets["subscription-trust"].(string)
	if mode == "fixed" && len(providers) != 0 {
		return fmt.Errorf("fixed subscription trust refuses proxy providers")
	}
	if len(providers) != 0 && targets["allow-dynamic-remote-grants"] != true {
		grants, err := lfRemoteGrantBindings(targets)
		if err != nil {
			return err
		}
		for _, grant := range grants {
			if grant.Binding == nil {
				return fmt.Errorf("mutable provider identities require explicit remote-grant trust")
			}
		}
	}
	return nil
}
