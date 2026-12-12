package route

import (
	"github.com/metacubex/chi/render"
	"github.com/metacubex/http"
	"github.com/metacubex/mihomo/component/lfguard"
	C "github.com/metacubex/mihomo/constant"
)

// Only the paired console's broker can reach this endpoint as a root peer.
func lfSpeed(w http.ResponseWriter, r *http.Request) {
	root, _ := r.Context().Value(lfControllerRoot{}).(bool)
	if !root || !lfguard.ManagedDelay() || lfguard.SingleEgress() || len(r.URL.RawQuery) > 96 {
		lfRefuseDelay(w, r, http.StatusForbidden, "speed test unavailable")
		return
	}
	query := r.URL.Query()
	if len(query) != 2 || len(query["direction"]) != 1 || len(query["sample"]) != 1 {
		lfRefuseDelay(w, r, http.StatusBadRequest, "invalid speed test")
		return
	}
	ctx, stop, ok := desktopController.begin(r.Context())
	if !ok {
		lfRefuseDelay(w, r, http.StatusForbidden, "proxy lease required")
		return
	}
	defer stop()
	proxy := r.Context().Value(CtxKeyProxy).(C.Proxy)
	result := lfguard.MeasureSpeed(ctx, proxy, query.Get("direction"), query.Get("sample"))
	if ctx.Err() != nil {
		lfRefuseDelay(w, r, http.StatusForbidden, "speed test cancelled")
		return
	}
	render.JSON(w, r, result)
}
