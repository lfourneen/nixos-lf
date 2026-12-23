package route

// The desktop forwarder exposes the managed UI and selector operations.
// Core mode and TUN belong to the system controller. The GUI may still send its
// normal control requests: accepting them as silent no-ops keeps its local
// preference path from showing an error or falling back to a core restart.
// Configuration replacement is discarded rather than applied; unknown writes
// stay forbidden.

import (
	"bytes"
	"encoding/json"
	"io"
	"strconv"
	"strings"

	"github.com/metacubex/chi"
	"github.com/metacubex/http"
	"github.com/metacubex/mihomo/component/lfguard"
)

// Managed PATCH fields are local/subsystem preferences, never core state.
var lfManagedPatchFields = map[string]struct{}{
	"mode": {},
	"tun":  {},
}

func lfPolicyUse(r chi.Router) {
	r.Use(lfPolicyMiddleware)
}

func lfPolicyMiddleware(next http.Handler) http.Handler {
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		status, message, discard := lfPolicyDisposition(r)
		if discard {
			w.WriteHeader(status)
			return
		}
		if status != 0 {
			w.Header().Set("Content-Type", "application/json")
			w.WriteHeader(status)
			_, _ = io.WriteString(w, `{"message":`+strconv.Quote(message)+`}`)
			return
		}
		next.ServeHTTP(w, r)
	})
}

// Match escaped segments so a slash inside an encoded node name is data.
// Keep new controller APIs private until their desktop use has been reviewed.
func lfDesktopRead(path string) bool {
	switch path {
	case "/", "/version", "/configs", "/rules", "/proxies", "/group", "/dns/query":
		return true
	}
	parts := strings.Split(strings.TrimPrefix(path, "/"), "/")
	switch parts[0] {
	case "proxies", "group":
		return len(parts) >= 2 && parts[1] != "" && (len(parts) == 2 ||
			len(parts) == 3 && (parts[2] == "delay" || parts[0] == "proxies" && parts[2] == "recovery-delay"))
	case "providers":
		return len(parts) >= 2 && (parts[1] == "rules" || parts[1] == "proxies") &&
			(len(parts) <= 3 || len(parts) == 4 && parts[1] == "proxies" && parts[3] == "healthcheck")
	}
	return false
}

func lfPolicyDisposition(r *http.Request) (int, string, bool) {
	root, _ := r.Context().Value(lfControllerRoot{}).(bool)
	escaped := r.URL.EscapedPath()
	if len(escaped) > 1 {
		escaped = strings.TrimSuffix(escaped, "/")
	}
	path := r.URL.Path
	if len(path) > 1 {
		path = strings.TrimSuffix(path, "/")
	}

	// Only a private Unix peer authenticated by the kernel can inspect live
	// sessions and logs or interrupt existing connections.
	switch {
	case r.Method == http.MethodGet || r.Method == http.MethodHead || r.Method == http.MethodOptions:
		if !root && !lfDesktopRead(escaped) {
			return http.StatusForbidden, "private controller endpoint", false
		}
		return 0, "", false
	case r.Method == http.MethodPatch && path == "/configs":
		return lfPolicyPatch(r)
	case r.Method == http.MethodPut && path == "/configs":
		// The GUI reloads its generated profile with PUT /configs. Applying it
		// would let a local preference replace the system-rendered profile and
		// a rejected reload triggers the GUI's restart fallback. Discard the
		// request and report success; the root controller owns real reloads.
		return http.StatusNoContent, "", true
	case (r.Method == http.MethodPut || r.Method == http.MethodDelete) && strings.HasPrefix(path, "/proxies/"):
		if name, ok := strings.CutPrefix(escaped, "/proxies/"); !root && (!ok || name == "" || strings.Contains(name, "/")) {
			return http.StatusForbidden, "private selector operation", false
		}
		if lfguard.SingleEgress() {
			return http.StatusForbidden, "egress is fixed; use sudo proxy-control egress to select a new snapshot", false
		}
		return 0, "", false
	case root && r.Method == http.MethodDelete && (path == "/connections" || strings.HasPrefix(path, "/connections/")):
		return 0, "", false
	}
	return http.StatusForbidden, "managed proxy policy rejects this runtime mutation; run clash-on to authorize configuration changes", false
}

// PATCH /configs is the GUI's mode and TUN toggle path. A mixed patch with any
// other field is not a control write and stays forbidden.
func lfPolicyPatch(r *http.Request) (int, string, bool) {
	body, err := io.ReadAll(io.LimitReader(r.Body, (1<<20)+1))
	if err != nil || len(body) > 1<<20 {
		return http.StatusBadRequest, "invalid configuration patch", false
	}
	r.Body = io.NopCloser(bytes.NewReader(body))
	if len(bytes.TrimSpace(body)) == 0 {
		return http.StatusNoContent, "", true
	}
	var patch map[string]json.RawMessage
	if err = json.Unmarshal(body, &patch); err != nil || patch == nil {
		return http.StatusBadRequest, "invalid configuration patch", false
	}
	for key := range patch {
		if _, ok := lfManagedPatchFields[key]; !ok {
			return http.StatusForbidden, "configuration is managed by the system controller; GUI configuration writes are forbidden", false
		}
	}
	return http.StatusNoContent, "", true
}
