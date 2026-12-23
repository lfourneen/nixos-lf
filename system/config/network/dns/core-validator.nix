{ config, lib, pkgs, ... }:

let
  p = config.my.proxy;
  m = config.my.machine;

  roles = {
    application = {
      port = m.ports.unbound;
      transport = m.ports.coreDnsTransport;
      budget = p.dnsQueryBudget.application;
    };

    infrastructure = {
      port = m.ports.socketGuestDns;
      transport = m.ports.coreDnsBootstrapTransport;
      budget = p.dnsQueryBudget.infrastructure;
    };
  } // lib.optionalAttrs p.runtimeRouting {
    identity = {
      port = m.ports.identityValidator;
      transport = m.ports.identityTransport;
      budget = p.dnsQueryBudget.infrastructure;
    };
  };

  settings = role: value: pkgs.writeText "mihomo-dns-${role}.conf" ''
    server:
      interface: 127.0.0.1@${toString value.port}
      username: ""
      chroot: ""
      directory: /var/lib/mihomo-dns-${role}
      pidfile: ""
      do-daemonize: no
      use-syslog: no
      logfile: ""
      module-config: "validator iterator"
      auto-trust-anchor-file: /var/lib/mihomo-dns-${role}/root.key
      tls-cert-bundle: /etc/ssl/certs/ca-certificates.crt
      val-permissive-mode: no
      ignore-cd-flag: yes
      harden-dnssec-stripped: yes
      val-clean-additional: yes
      ede: yes
      do-ip6: ${if config.networking.enableIPv6 then "yes" else "no"}
      num-threads: 1
      num-queries-per-thread: ${toString value.budget}
      outgoing-range: ${toString (value.budget * 2)}
      incoming-num-tcp: ${toString value.budget}
      outgoing-num-tcp: ${toString value.budget}
      msg-cache-size: ${if role == "application" then "16m" else "4m"}
      rrset-cache-size: ${if role == "application" then "32m" else "8m"}
      serve-expired: ${if role == "application" then "yes" else "no"}
      ${lib.optionalString (role == "application") (lib.concatStringsSep "\n      " [
        "prefetch: yes"
        "prefetch-key: yes"
        "serve-expired-ttl: 300"
        "serve-expired-ttl-reset: no"
        "serve-expired-reply-ttl: 30"
        "serve-expired-client-timeout: ${toString p.dnsStaleWaitMilliseconds}"
        "ede-serve-expired: yes"
      ])}
      do-not-query-localhost: no
      ${lib.concatMapStrings (cidr: "private-address: ${cidr}\n")
        (config.services.unbound.settings.server.private-address or [ ])}
      ${lib.concatMapStrings (suffix: ''
        local-zone: "${suffix}." transparent
        domain-insecure: "${suffix}."
        private-domain: "${suffix}."
      '') (lib.attrNames p.privateSplitDns)}
    forward-zone:
      name: "."
      forward-tcp-upstream: yes
      forward-first: no
      forward-addr: 127.0.0.1@${toString value.transport}
    ${lib.concatMapStrings (suffix: ''
      forward-zone:
        name: "${suffix}."
        forward-tcp-upstream: yes
        forward-first: no
        forward-no-cache: yes
        forward-addr: 127.0.0.1@${toString value.transport}
    '') (lib.attrNames p.privateSplitDns)}
  '';

in
{
  options.my.proxy.coreValidatorConfigs = lib.mkOption {
    type = lib.types.attrsOf lib.types.path;
    internal = true;
  };
  config = lib.mkIf p.localDnssec {
    my.proxy.coreValidatorConfigs = lib.mapAttrs settings roles;
    systemd.services = lib.optionalAttrs (!p.microvmEnabled) (lib.mapAttrs' (role: value:
      lib.nameValuePair "mihomo-dns-${role}" {
        description = "Local DNSSEC validator for core ${role} queries";
        unitConfig = lib.optionalAttrs (role == "identity") {
          ConditionPathExists = "/run/mihomo-core/chain/mihomo.yaml";
        };
        requires = [ "mihomo-core-network.service" ];
        after = [ "mihomo-core-network.service" ];
        bindsTo = [ "mihomo-core-network.service" ];

        preStart = ''
          if [ ! -s /var/lib/mihomo-dns-${role}/root.key ]; then
            ${pkgs.coreutils}/bin/install -m 0600 ${pkgs.dns-root-data}/root.key /var/lib/mihomo-dns-${role}/root.key
          fi
          ${config.services.unbound.package}/bin/unbound-checkconf ${settings role value}
        '';

        serviceConfig = {
          ExecStart = "${config.services.unbound.package}/bin/unbound -d -c ${settings role value}";
          NetworkNamespacePath = p.coreTopology.namespacePath;
          User = "unbound";
          Group = "unbound";
          StateDirectory = "mihomo-dns-${role}";
          StateDirectoryMode = "0700";
          CapabilityBoundingSet = "";
          NoNewPrivileges = true;
          ProtectSystem = "strict";
          ProtectHome = true;
          PrivateDevices = true;
          PrivateTmp = true;
          ProtectKernelTunables = true;
          ProtectKernelModules = true;
          ProtectControlGroups = true;
          RestrictNamespaces = true;
          RestrictAddressFamilies = [ "AF_INET" "AF_INET6" "AF_UNIX" "AF_NETLINK" ];
          MemoryMax = "256M";
          TasksMax = 16;
          LimitNOFILE = value.budget * 6 + 128;
          Restart = "on-failure";
          RestartSec = 2;
        };
      }) roles // {
        mihomo = {
          requires = [ "mihomo-dns-application.service" "mihomo-dns-infrastructure.service" ]
            ++ lib.optional p.runtimeRouting "mihomo-dns-identity.service";
          after = [ "mihomo-dns-application.service" "mihomo-dns-infrastructure.service" ]
            ++ lib.optional p.runtimeRouting "mihomo-dns-identity.service";
        };
      });
  };
}
