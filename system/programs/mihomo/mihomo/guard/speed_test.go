package lfguard

import (
	"bytes"
	"context"
	"crypto/tls"
	"crypto/x509"
	"io"
	"net"
	"net/http"
	"net/http/httptest"
	"strconv"
	"sync/atomic"
	"testing"
	"time"
)

func TestSpeedTransfer(t *testing.T) {
	var requests atomic.Int32
	var mode atomic.Int32
	server := httptest.NewTLSServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		requests.Add(1)
		if r.Host != speedHost || r.Header.Get("Accept-Encoding") != "identity" {
			t.Error("wrong host or encoding")
		}
		switch mode.Load() {
		case 1:
			http.Redirect(w, r, "https://other.invalid/", 302)
			return
		case 2:
			w.Write([]byte("short"))
			return
		case 3:
			<-r.Context().Done()
			return
		}
		switch r.Method {
		case "GET":
			if r.URL.RequestURI() != "/__down?bytes=1048576" {
				t.Error("wrong download cap")
			}
			for i := 0; i < 4; i++ {
				time.Sleep(12 * time.Millisecond)
				w.Write(make([]byte, 1<<18))
			}
		case "POST":
			data, err := io.ReadAll(r.Body)
			if r.URL.RequestURI() != "/__up" || err != nil || len(data) != 1<<19 || bytes.Equal(data, make([]byte, len(data))) {
				t.Error("wrong upload")
			}
			time.Sleep(65 * time.Millisecond)
			w.WriteHeader(204)
		default:
			t.Error("unexpected method")
		}
	}))
	defer server.Close()
	roots := x509.NewCertPool()
	roots.AddCert(server.Certificate())
	config := &tls.Config{RootCAs: roots, ServerName: "example.com"}
	dial := func(ctx context.Context) (net.Conn, error) {
		time.Sleep(20 * time.Millisecond)
		return (&net.Dialer{}).DialContext(ctx, "tcp", server.Listener.Addr().String())
	}
	for _, direction := range []string{"download", "upload"} {
		result := speedTransfer(context.Background(), direction, "batch", config, dial)
		size, minMS := int64(1<<20), 45.
		if direction == "upload" {
			size, minMS = 1<<19, 60
		}
		if result.Status != "ok" || result.Bytes != size || result.SetupMS < 19 || result.ElapsedMS < minMS {
			t.Fatalf("%s: %+v", direction, result)
		}
	}
	for i := int32(1); i <= 2; i++ {
		mode.Store(i)
		if result := speedTransfer(context.Background(), "download", "batch", config, dial); result.Status != "failed" || result.Bytes != 0 {
			t.Fatal(result)
		}
	}
	if result := speedTransfer(context.Background(), "download", "batch", nil, dial); result.Status != "failed" || requests.Load() != 4 {
		t.Fatal("untrusted TLS sent a payload or redirect followed")
	}
	mode.Store(3)
	ctx, cancel := context.WithTimeout(context.Background(), 250*time.Millisecond)
	defer cancel()
	if result := speedTransfer(ctx, "download", "batch", config, dial); result.Status != "timeout" {
		t.Fatal(result)
	}
	ctx, stop := context.WithCancel(context.Background())
	stop()
	if result := speedTransfer(ctx, "upload", "single", config, dial); result.Status != "cancelled" {
		t.Fatal(result)
	}
	if result := speedTransfer(context.Background(), "upload", "other", config, dial); result.Status != "failed" {
		t.Fatal(result)
	}
}

// Exercise both phases using a local TLS endpoint. Neither slow links nor
// retries may change the payload cap or put partial bytes in a rate.
func TestSingleSpeed(t *testing.T) {
	for _, scenario := range []string{"full", "slow", "stalled", "truncated", "invalid", "limited", "denied", "cancelled", "reconnect"} {
		for _, direction := range []string{"download", "upload"} {
			t.Run(scenario+"/"+direction, func(t *testing.T) {
				size := int64(4 << 20)
				if direction == "upload" {
					size /= 2
				}
				ctx, cancel := context.WithTimeout(context.Background(), 3*time.Second)
				defer cancel()
				var calls, dials atomic.Int32
				server := httptest.NewTLSServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
					i := calls.Add(1)
					want := size / 16
					if i == 2 {
						want = size - want
					}
					if i > 2 || r.Host != speedHost {
						t.Error("unexpected request", i)
					}
					if direction == "download" {
						if r.Method != "GET" || r.URL.RequestURI() != "/__down?bytes="+strconv.FormatInt(want, 10) {
							t.Error("incorrect download size", r.URL)
						}
					} else if n, err := io.Copy(io.Discard, r.Body); err != nil || n != want || r.ContentLength != want || r.Method != "POST" || r.URL.Path != "/__up" {
						t.Error("incorrect upload size", n, err)
					}
					if scenario == "slow" {
						time.Sleep(230 * time.Millisecond)
					}
					if i == 2 {
						switch scenario {
						case "stalled":
							<-r.Context().Done()
							return
						case "cancelled":
							cancel()
							return
						case "truncated":
							w.Header().Set("Content-Length", "1000")
							w.Write([]byte("short"))
							return
						case "invalid":
							w.Header().Set("Content-Encoding", "gzip")
						case "limited":
							w.WriteHeader(429)
							return
						case "denied":
							w.WriteHeader(403)
							return
						}
					}
					if direction == "download" {
						w.Write(make([]byte, want))
					} else {
						w.WriteHeader(204)
					}
				}))
				defer server.Close()
				roots := x509.NewCertPool()
				roots.AddCert(server.Certificate())
				config := &tls.Config{RootCAs: roots, ServerName: "example.com"}
				dial := func(ctx context.Context) (net.Conn, error) {
					if dials.Add(1) == 1 && scenario == "reconnect" {
						return nil, io.EOF
					}
					return (&net.Dialer{}).DialContext(ctx, "tcp", server.Listener.Addr().String())
				}
				result := speedTransfer(ctx, direction, "single", config, dial)
				status, reason, n, requests := "ok", "", size, int32(2)
				switch scenario {
				case "slow":
					reason, n, requests = "budget", size/16, 1
				case "truncated":
					reason, n = "interrupted", size/16
				case "stalled":
					reason, n = "timeout", size/16
				case "cancelled":
					status, n = "cancelled", 0
				case "invalid", "limited", "denied":
					status, n = "failed", 0
					reason = map[string]string{"invalid": "invalid", "limited": "rate-limit", "denied": "forbidden"}[scenario]
				}
				if result.Status != status || result.Reason != reason || result.Bytes != n || calls.Load() != requests {
					t.Fatalf("got %+v over %d requests", result, calls.Load())
				}
				if scenario == "full" && dials.Load() != 1 {
					t.Error("did not reuse the verified connection")
				}
			})
		}
	}
}
