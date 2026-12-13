{ pkgs }:

pkgs.unstable.tailscale.overrideAttrs (old: {
  postPatch = (old.postPatch or "") + ''
    substituteInPlace control/ts2021/client.go \
      --replace-fail 'MaxConnsPerHost: 1,' 'MaxConnsPerHost: 1,
        // A route change can strand the shared connection. Check it before
        // the 120s map watchdog cancels only the current stream.
        HTTP2: &http.HTTP2Config{
          SendPingTimeout: 75 * time.Second,
          PingTimeout:     15 * time.Second,
        },'
    gofmt -w control/ts2021/client.go
  '';

  # Test the patched client against an in-memory Noise server, without
  # a login, a host network or a live coordination server.
  doCheck = true;
  checkPhase = ''
    runHook preCheck
    cp ${../../../../tests/network/tailscale/control_reconnect_test.go} control/ts2021/control_reconnect_test.go
    go test -mod=vendor -count=1 -timeout=30s ./control/ts2021 -use-test-memnet
    runHook postCheck
  '';
})
