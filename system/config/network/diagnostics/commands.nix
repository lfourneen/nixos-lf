{ pkgs, config, lib, ... }:

let
  statusPython = pkgs.python3.withPackages (p: [ p.pyyaml ]);
  settings = import ./settings.nix { inherit pkgs config lib; };
  legacyProfileDirectory = config.my.proxy.legacyProfileDirectory or null;

in
{
  environment.systemPackages = [ (pkgs.writeShellScriptBin "proxy-status" ''
    exec ${statusPython}/bin/python3 ${../../../../home/config/mihomo/status.py} ${../proxy/state.py} \
      --max-age ${toString config.my.proxy.stateMaxAgeSeconds} \
      --verification-max-age ${toString config.my.proxy.verificationMaxAgeSeconds} \
      ${lib.optionalString (legacyProfileDirectory != null) "--profiles ${lib.escapeShellArg "${legacyProfileDirectory}/profiles.yaml"}"} \
      ${lib.optionalString config.my.proxy.proxyOnly "--proxy-only"} ${lib.optionalString config.my.proxy.controlledSources "--controlled-source"} "$@"
  '') (pkgs.writeShellScriptBin "proxy-inspect" ''
    exec ${statusPython}/bin/python3 ${./inspect.py} ${settings} "$@"
  '') (pkgs.writeShellScriptBin "proxy-policy" ''
    exec ${statusPython}/bin/python3 ${./inspect.py} ${settings} --policy-only
  '') ];
}
