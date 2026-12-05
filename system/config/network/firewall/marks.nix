{ config, lib, ... }:

let
  p = config.my.proxy;
  uint32Max = 4294967295;
  bit = p.coreLinkConnmarkBit;
  family = p.firewallMarks;
  values = map lib.fromHexString (lib.attrValues family);

  # Guest owners use a stable conntrack identity derived from the fixed UID.
  guestPolicy = import ../guests/policy.nix { inherit config lib; };

  identities = values ++ guestPolicy.socketMarkValues;

in
{
  options.my.proxy = {
    firewallMarks = lib.mkOption {
      type = lib.types.attrsOf lib.types.str;
      internal = true;
      readOnly = true;
      default = {
        appConnmark = "0x4c460001";
        sourceRecoveryConnmark = "0x4c460003";
        directDnsConnmark = "0x4c460004";
        tailnetServiceConnmark = "0x4c460005";
        exitProbeConnmark = "0x4c460006";
        outerMark = "0x4c460010";
        probeMark = "0x4c460011";
        echoMark = "0x4c460012";
        loopbackReplyMark = "0x4c46fffe";
      };
      description = "Named allocations in the managed firewall mark family.";
    };

    coreLinkConnmarkBit = lib.mkOption {
      type = lib.types.ints.between 1 uint32Max;
      default = 2147483648;
      description = "Single conntrack bit recording that the connection entered the core veth.";
    };

    connmarkIdentityMask = lib.mkOption {
      type = lib.types.ints.unsigned;
      internal = true;
      readOnly = true;
      default = builtins.bitXor uint32Max bit;
      description = "Conntrack identity bits after excluding the core veth flag.";
    };
  };

  config.assertions = [
    {
      assertion = lib.all (mark: builtins.match "0x4c46[0-9a-f]{4}" mark != null)
        (lib.attrValues family) && lib.length (lib.unique values) == lib.length values
        && lib.intersectLists values guestPolicy.socketMarkValues == [ ];
      message = "Managed firewall marks must be distinct allocations in the 0x4c46 family outside socket-guest identities.";
    }
    {
      assertion = builtins.bitAnd bit (bit - 1) == 0
        && lib.all (mark: mark <= uint32Max && builtins.bitAnd mark p.connmarkIdentityMask == mark) identities;
      message = "The core veth conntrack flag must be a single bit outside all managed and socket-guest marks.";
    }
  ];
}
