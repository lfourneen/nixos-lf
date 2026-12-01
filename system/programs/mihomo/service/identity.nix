{ config, lib, ... }:

let
  uid = config.my.machine.uids.mihomoCore;

in
{
  users.groups.mihomo-core = { };
  users.users.mihomo-core = {
    inherit uid;
    isSystemUser = true;
    group = "mihomo-core";
    description = "Managed Mihomo core";
    home = "/var/lib/mihomo-core";
  };
  users.users.mihomo-validate = {
    isSystemUser = true;
    uid = config.my.machine.uids.mihomoValidate;
    group = "mihomo-core";
    description = "Capability-free proxy configuration validation";
  };

  assertions = [{
    assertion = uid > 0 && config.users.users.mihomo-core.uid == uid
      && lib.count (u: u.uid == uid) (lib.attrValues config.users.users) == 1;
    message = "The Mihomo core requires its own non-root, pinned UID.";
  } {
    assertion = config.my.machine.uids.mihomoValidate > 0
      && lib.count (u: u.uid == config.my.machine.uids.mihomoValidate) (lib.attrValues config.users.users) == 1;
    message = "The proxy validator requires a fixed UID separate from all live transports.";
  }];
}
