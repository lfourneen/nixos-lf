"""Reject an upstream upgrade that changes the reviewed Linux UDP mark path.

These source checks accompany the real CLI/socket checks in proxy-tailscale-vm;
they do not replace kernel tests or review of upstream networking changes.
"""

from pathlib import Path
import re
import sys


def check(source, expected):
    constants = (source / "tsconst/linuxfw.go").read_text()
    match = re.search(r"\bLinuxBypassMarkNum\s*=\s*(0x[0-9a-fA-F]+|[0-9]+)\s*$",
                      constants, re.MULTILINE)
    if not match or int(match.group(1), 0) != expected:
        raise ValueError("LinuxBypassMarkNum changed; review the firewall and rerun proxy-tailscale-vm")
    linux = (source / "net/netns/netns_linux.go").read_text()
    if not re.search(r"unix\.SetsockoptInt\([^\n]*unix\.SO_MARK,\s*tsconst\.LinuxBypassMarkNum\)", linux):
        raise ValueError("Tailscale no longer sets the reviewed SO_MARK")
    if not re.search(r"if UseSocketMark\(\)\s*\{\s*sockErr = setBypassMark\(fd\)", linux):
        raise ValueError("Tailscale socket control changed; review mark/fallback behavior")
    magicsock = (source / "wgengine/magicsock/magicsock.go").read_text()
    # The ping path also uses this listener, so match the UDP bind itself.
    listener = r"netns\.Listener\(c\.logf, c\.netMon\)"
    if "sockopts.BindUDPGroup(" in magicsock:
        if not re.search(r"sockopts\.BindUDPGroup\(\s*ctx,\s*[^\n]+,\s*c\.udpSockets,\s*"
                         + listener + r"\.Control,", magicsock):
            raise ValueError("magicsock UDP socket groups lost the reviewed Linux socket control")
        reuseport = (source / "net/sockopts/reuseport.go").read_text()
        for call in ("listenUDP(ctx, control, network, port)",
                     "return control(network, address, c)",
                     "listenUDP(ctx, joining, network, boundPort)",
                     "net.ListenConfig{Control: control}"):
            if call not in reuseport:
                raise ValueError("UDP socket group binding changed; review per-socket mark behavior")
    elif not re.search(r"nettype\.MakePacketListenerWithNetIP\(" + listener
                       + r"\)\.ListenPacket\(ctx, network, addr\)", magicsock):
        raise ValueError("magicsock UDP binding lost the reviewed Linux socket control")
    standalone = (source / "net/netcheck/standalone.go").read_text()
    for family in ("udp4", "udp6"):
        if not re.search(r'netns\.Listener\(c\.logf, c\.NetMon\)\)\.ListenPacket\(ctx, "'
                         + family + r'", bindAddr\)', standalone):
            raise ValueError(f"standalone {family} STUN socket control changed")


if __name__ == "__main__":
    try:
        check(Path(sys.argv[1]), int(sys.argv[2]))
    except (OSError, ValueError) as error:
        sys.exit(f"Tailscale transport contract: {error}")
