{ lib, ports, sourceRecovery ? false, privateSplit ? false, extra ? [ ] }:

lib.unique (map toString ([
  ports.mihomoMixed ports.mihomoStrict ports.mihomoIdentity ports.mihomoDns ports.mihomoTproxy
  ports.gostHttp ports.gostRedirect ports.dnsmasq ports.unbound ports.socketGuestDns
  ports.coreDnsTransport ports.coreDnsBootstrapTransport ports.coreLoopback ports.coreRealDns
  ports.unboundInfrastructure ports.coreInfrastructureDns ports.identityTransport ports.identityValidator
] ++ lib.optional sourceRecovery ports.sourceRecoveryDns
  ++ lib.optional privateSplit ports.privateSplitDns ++ extra))
