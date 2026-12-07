package config

import (
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"io"
	"os"
	"path/filepath"
	"regexp"
	"syscall"
)

var lfSourceID = regexp.MustCompile(`^[a-z0-9][a-z0-9-]{0,63}$`)
var lfSourceDigest = regexp.MustCompile(`^[a-f0-9]{64}$`)

type lfRemoteGrant struct {
	Binding *json.RawMessage `json:"binding"`
}

func lfRemoteGrantBindings(targets map[string]any) ([]lfRemoteGrant, error) {
	data, err := json.Marshal(targets["remote-target-grants"])
	if err != nil {
		return nil, err
	}
	var grants []lfRemoteGrant
	err = json.Unmarshal(data, &grants)
	return grants, err
}

// ParseWithManagedSource binds the root-owned source manifest to the exact
// config bytes read by the ordinary on-disk loader. Stage verifies that this
// manifest belongs to the registered source and authorized snapshot.
func ParseWithManagedSource(buf []byte, path string) (*Config, error) {
	raw, err := UnmarshalRawConfig(buf)
	if err != nil {
		return nil, err
	}
	if os.Getenv("LF_MANAGED_PROXY_POLICY") != "" {
		grants, err := lfRemoteGrantBindings(raw.LFPrivateTargets)
		if err != nil {
			return nil, err
		}
		for _, grant := range grants {
			if grant.Binding != nil {
				raw.lfSource = lfManagedSource(buf, path)
				break
			}
		}
	}
	return ParseRawConfig(raw)
}

func lfManagedSource(buf []byte, path string) string {
	if filepath.Base(path) != "mihomo.yaml" {
		return ""
	}
	file, err := os.OpenFile(filepath.Join(filepath.Dir(path), "source-manifest.json"), os.O_RDONLY|syscall.O_NOFOLLOW|syscall.O_NONBLOCK, 0)
	if err != nil {
		return ""
	}
	defer file.Close()
	info, err := file.Stat()
	if err != nil || !info.Mode().IsRegular() || info.Mode().Perm()&0022 != 0 {
		return ""
	}
	owner, known := info.Sys().(*syscall.Stat_t)
	if !known || owner.Uid != 0 {
		return ""
	}
	const manifestLimit = 1 << 20
	data, err := io.ReadAll(io.LimitReader(file, manifestLimit+1))
	if err != nil || len(data) > manifestLimit {
		return ""
	}
	var manifest struct {
		Schema   int    `json:"schema"`
		Source   string `json:"source_id"`
		Revision string `json:"revision"`
		YAML     string `json:"yaml"`
	}
	digest := sha256.Sum256(buf)
	if json.Unmarshal(data, &manifest) != nil || (manifest.Schema != 1 && manifest.Schema != 2) ||
		!lfSourceID.MatchString(manifest.Source) || !lfSourceDigest.MatchString(manifest.Revision) ||
		manifest.YAML != hex.EncodeToString(digest[:]) {
		return ""
	}
	return manifest.Source
}
