package ts2021

import (
	"context"
	"io"
	"net"
	"net/http"
	"testing"
	"testing/synctest"
	"time"

	"golang.org/x/net/http2"
	"tailscale.com/net/memnet"
	"tailscale.com/net/netmon"
	"tailscale.com/net/tsdial"
	"tailscale.com/tstest/nettest"
	"tailscale.com/types/key"
)

// Exercise the real Noise upgrade and connection pool with a fake clock.
func TestControlReconnect(t *testing.T) {
	t.Run("no replies", func(t *testing.T) {
		testControlReconnect(t, memnet.Conn.SetReadBlock)
	})
	t.Run("blocked writes", func(t *testing.T) {
		testControlReconnect(t, memnet.Conn.SetWriteBlock)
	})
}

func testControlReconnect(t *testing.T, block func(memnet.Conn, bool) error) {
	synctest.Test(t, func(t *testing.T) {
		nw := new(memnet.Network)
		serverKey := key.NewMachine()
		server := nettest.NewHTTPServer(nw, &Upgrader{
			h2srv:        new(http2.Server),
			noiseKeyPriv: serverKey,
			logf:         t.Logf,
			httpBaseConfig: &http.Server{Handler: http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
				if r.URL.Path == "/map" {
					w.(http.Flusher).Flush()
					<-r.Context().Done()
				}
			})},
		})
		defer server.Close()

		dialer := tsdial.NewDialer(netmon.NewStatic())
		defer dialer.Close()
		dials := make(chan memnet.Conn, 2)
		dialer.SetSystemDialer(func(ctx context.Context, network, addr string) (net.Conn, error) {
			c, err := nw.Dial(ctx, network, addr)
			if err == nil {
				dials <- c.(memnet.Conn)
			}
			return c, err
		})
		client, err := NewClient(ClientOpts{
			Dialer: dialer, ServerURL: server.URL,
			PrivKey: key.NewMachine(), ServerPubKey: serverKey.Public(),
		})
		if err != nil {
			t.Fatal(err)
		}
		defer client.Close()

		ctx, cancel := context.WithCancel(t.Context())
		defer cancel()
		res, err := client.Post(ctx, "/map", key.NodePublic{}, nil)
		if err != nil {
			t.Fatal(err)
		}
		defer res.Body.Close()
		// A quiet map stream that acknowledges pings must survive.
		first := <-dials
		time.Sleep(3 * time.Minute)
		synctest.Wait()
		if err := block(first, true); err != nil {
			t.Fatalf("healthy connection did not survive idle period: %v", err)
		}

		// Lose traffic without a FIN or RST. The transport should close
		// the connection before controlclient cancels the map request.
		start := time.Now()
		watchdog := time.AfterFunc(120*time.Second, cancel)
		defer watchdog.Stop()
		if _, err := io.Copy(io.Discard, res.Body); err == nil || ctx.Err() != nil {
			t.Fatal("transport did not break the stalled stream before the map watchdog")
		}
		t.Logf("stalled stream closed after %s", time.Since(start))
		next, err := client.Post(t.Context(), "/retry", key.NodePublic{}, nil)
		if err != nil {
			t.Fatal(err)
		}
		defer next.Body.Close()
		if next.StatusCode != http.StatusOK || len(dials) != 1 {
			t.Fatal("next request did not recover on a fresh connection")
		}
	})
}
