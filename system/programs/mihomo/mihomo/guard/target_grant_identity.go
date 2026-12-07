package lfguard

import (
	"context"
	"crypto/sha256"
	"crypto/x509"
	"encoding/base64"
	"encoding/hex"
	"fmt"
	"regexp"
	"strings"
	"unicode"

	C "github.com/metacubex/mihomo/constant"
)

var grantSource = regexp.MustCompile(`^[a-z0-9][a-z0-9-]{0,63}$`)
var grantPeer = regexp.MustCompile(`^((vless|vmess|trojan):(reality|tls-leaf)|(http|socks5):tls-leaf):[a-f0-9]{64}$`)

func validGrantBinding(identity C.LFLeafIdentity) bool {
	return grantSource.MatchString(identity.Source) && grantPeer.MatchString(identity.Peer)
}

func transportFields(mapping map[string]any) map[string]any {
	fields := make(map[string]any, len(mapping))
	for key, value := range mapping {
		// Keep this consistent with the upstream adapter decoder's aliases.
		if strings.ContainsFunc(key, func(r rune) bool { return r > unicode.MaxASCII }) {
			return nil
		}
		key = strings.ToLower(strings.ReplaceAll(key, "_", "-"))
		if _, duplicate := fields[key]; duplicate {
			return nil
		}
		fields[key] = value
	}
	return fields
}

// Only the plain TCP envelopes below reach the peer checks before sending a
// target. Reality's TLS path already verifies possession of its configured key.
func transportPeer(mapping map[string]any) string {
	fields := transportFields(mapping)
	kind, _ := mapping["type"].(string)
	if fields == nil || !strictCertificateChecks(mapping) {
		return ""
	}
	for _, key := range []string{"dialer-proxy", "plugin", "smux", "shadow-tls-opts", "restls-opts", "jls-opts", "tlsmirror-opts"} {
		if transportValuePresent(fields[key]) {
			return ""
		}
	}
	network := fields["network"]
	if network != nil && network != "" && network != "tcp" {
		return ""
	}
	switch kind {
	case "trojan":
	case "vless", "vmess", "http", "socks5":
		if fields["tls"] != true {
			return ""
		}
	default:
		return ""
	}
	if transportValuePresent(fields["reality-opts"]) {
		if kind == "http" || kind == "socks5" {
			return ""
		}
		options, ok := fields["reality-opts"].(map[string]any)
		if !ok {
			return ""
		}
		text, _ := transportFields(options)["public-key"].(string)
		key, err := base64.RawURLEncoding.DecodeString(text)
		if err != nil || len(key) != 32 {
			return ""
		}
		return fmt.Sprintf("%s:reality:%x", kind, sha256.Sum256(key))
	}
	pin, _ := fields["fingerprint"].(string)
	pin = strings.ToLower(strings.TrimSpace(strings.ReplaceAll(pin, ":", "")))
	if bytes, err := hex.DecodeString(pin); err == nil && len(bytes) == sha256.Size {
		return kind + ":tls-leaf:" + pin
	}
	return ""
}

// Compiled into the exact inline proxy object, never supplied by proxy YAML
// or inherited by a mutable provider when it parses a same-named node.
func GrantLeafIdentity(mapping map[string]any, source string) C.LFLeafIdentity {
	p := current.Load()
	if p == nil || source == "" {
		return C.LFLeafIdentity{}
	}
	name, _ := mapping["name"].(string)
	for _, grant := range p.RemoteTargetGrants {
		if grant.Proxy == name && grant.Binding != nil && grant.Binding.Source == source &&
			transportPeer(mapping) == grant.Binding.Peer {
			return *grant.Binding
		}
	}
	return C.LFLeafIdentity{}
}

type grantTLSKey struct{}

type grantTLSProof struct {
	pin      string
	required bool
	verified bool
}

func BeginGrantTLS(ctx context.Context, metadata *C.Metadata) context.Context {
	if _, pin, ok := strings.Cut(metadata.LFEgressIdentity.Peer, ":tls-leaf:"); ok {
		return context.WithValue(ctx, grantTLSKey{}, &grantTLSProof{pin: pin, required: metadata.LFGrantPeerRequired})
	}
	return ctx
}

func VerifyGrantTLS(ctx context.Context, certificates []*x509.Certificate) error {
	proof, _ := ctx.Value(grantTLSKey{}).(*grantTLSProof)
	if proof == nil {
		return nil
	}
	if len(certificates) != 0 {
		actual := sha256.Sum256(certificates[0].Raw)
		proof.verified = hex.EncodeToString(actual[:]) == proof.pin
	}
	if !proof.verified && proof.required {
		return fmt.Errorf("managed target guard: TLS leaf identity differs")
	}
	return nil
}

// A public first destination may use an upstream CA-chain pin. A reused UDP
// association gains bound-grant authority only if it verified the leaf itself.
func FinishGrantTLS(ctx context.Context, metadata *C.Metadata) bool {
	proof, _ := ctx.Value(grantTLSKey{}).(*grantTLSProof)
	if proof == nil || proof.verified {
		return true
	}
	metadata.LFEgressIdentity = C.LFLeafIdentity{}
	return !proof.required
}
