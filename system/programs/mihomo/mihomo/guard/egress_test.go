package lfguard

import (
	"strings"
	"testing"
)

func TestLFManagedExitObservationsRequireOneCompletePublicAddressPerFamily(t *testing.T) {
	v4 := traceAddress([]byte("fl=dummy\nip=8.8.8.8\nhttp=http/1.1\n"), true)
	v6 := traceAddress([]byte("ip=2001:4860:4860::8888\n"), false)
	if !(ObservedExit{v4, v6}).Complete() || (ObservedExit{v4: v4}).Complete() || (ObservedExit{v6: v6}).Complete() {
		t.Fatal("an incomplete reference must never match")
	}
	for _, line := range []string{"", "ip=8.8.8.8", "ip=8.8.8.8\nip=8.8.8.8\n", "ip=10.0.0.1\n",
		"ip=127.0.0.1\n", "ip=::ffff:8.8.8.8\n", "ip=2606:4700::1\n", "ip=foo\n", "ip=8.8.8.8\n" + strings.Repeat("x", 4096) + "\n"} {
		if traceAddress([]byte(line), true).IsValid() {
			t.Fatal("accepted a malformed or wrong-family observation")
		}
	}
	if traceAddress([]byte("ip=2001:4860:4860::8888%eth0\n"), false).IsValid() {
		t.Fatal("accepted a scoped observation")
	}
}
