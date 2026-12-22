{ pkgs, config, lib, ... }:

let
  desktopKey = "${config.users.users.${config.my.machine.desktopUser}.home}/.config/sops/age/keys.txt";

  systemKey = config.my.secrets.systemAgeKey;

  # /persist and /var/lib are outside every desktop home.
  safeSystemKeyPath =
    lib.hasPrefix "/persist/" systemKey.file
    || lib.hasPrefix "/var/lib/" systemKey.file;

in
{
  options.my.secrets.systemAgeKey = {
    enable = lib.mkOption {
      type = lib.types.bool;
      default = true;
      description = ''
        Decrypt system secrets with the root-only Age identity at
        my.secrets.systemAgeKey.file instead of the desktop key. Copy an
        existing identity with scripts/system-age-key.py --adopt; its recipient
        does not change. Set this to false only to fall back to
        ~/.config/sops/age/keys.txt.
      '';
    };

    file = lib.mkOption {
      type = lib.types.str;
      default = "/persist/secrets/age/system.key";
      description = ''
        Absolute path of the root-only Age private key. It must not live below
        a user home directory.
      '';
    };
  };

  config = {
    assertions = [
      {
        assertion = !systemKey.enable || safeSystemKeyPath;
        message = ''
          my.secrets.systemAgeKey.file (${systemKey.file}) must live under
          /persist or /var/lib so the desktop identity cannot read the system
          secrets key.
        '';
      }
    ];

    # The key directory exists only when the option is enabled.
    systemd.tmpfiles.rules = lib.optional systemKey.enable
      "d /persist/secrets/age 0700 root root - -";

    # Fail before services start instead of letting sops-install-secrets fail
    # without an actionable message when the key has not been adopted yet.
    system.activationScripts = lib.optionalAttrs systemKey.enable {
      system-secrets-key = ''
        if [ ! -f "${systemKey.file}" ] || [ -L "${systemKey.file}" ]; then
          echo "my.secrets.systemAgeKey is enabled but ${systemKey.file} is missing or not a regular file." >&2
          echo "Run scripts/system-age-key.py --adopt ~/.config/sops/age/keys.txt, or set my.secrets.systemAgeKey.enable = false." >&2
          exit 1
        fi
        key_mode="$(${pkgs.coreutils}/bin/stat -c %a -- "${systemKey.file}")"
        key_owner="$(${pkgs.coreutils}/bin/stat -c %u -- "${systemKey.file}")"
        case "$key_mode" in
          400|600) ;;
          *)
            echo "my.secrets.systemAgeKey.file must be mode 400 or 600, found $key_mode." >&2
            exit 1
            ;;
        esac
        if [ "$key_owner" != 0 ]; then
          echo "my.secrets.systemAgeKey.file must be owned by root, found uid $key_owner." >&2
          exit 1
        fi
      '';
    };

    sops = {
      defaultSopsFile = ../secrets/secrets.yaml;

      # System services decrypt with the root-only identity by default. With
      # the option disabled, the desktop identity remains the only key.
      age.keyFile = if systemKey.enable then systemKey.file else desktopKey;

      useSystemdActivation = true;  # render secrets at every boot (/run is tmpfs; activation-script mode loses secrets on reboot)

      secrets = {
        "hermes_api_key" = {};
        "hermes_soul" = { sopsFile = ../secrets/soul.yaml; key = "soul"; };
        "workbench" = { sopsFile = ../secrets/workbench.yaml; };

        # Registered sources allowed to drop unlisted insecure leaves on
        # import, one source id per line. Missing or invalid input stays strict.
        "insecure_sources" = {
          sopsFile = ../secrets/whitelist.yaml;
          owner = "root";
          group = "root";
          mode = "0400";
        };
      } // lib.genAttrs [
        "matrix_domain" "matrix_owner" "matrix_room" "matrix_user_id" "matrix_policy"
        "matrix_access_token" "matrix_recovery_key" "matrix_crypto_seed" "matrix_conduit_seed"
      ] (_: { sopsFile = ../secrets/matrix-secrets.yaml; mode = "0400"; });

      # Only PID 1 reads Matrix environment files. The local CLI and dashboard
      # get the model key alone. Provisioning passwords stay encrypted.
      templates."matrix-conduit.env" = {
        content = ''CONDUIT_SERVER_NAME="${config.sops.placeholder.matrix_domain}"'';
        mode = "0400";
      };
      templates."hermes-matrix.env" = {
        content = ''
          MATRIX_HOMESERVER=http://127.0.0.1:6167
          MATRIX_E2EE_MODE=required
          MATRIX_DEVICE_ID=HERMES01
          MATRIX_USER_ID="${config.sops.placeholder.matrix_user_id}"
          MATRIX_ACCESS_TOKEN="${config.sops.placeholder.matrix_access_token}"
          MATRIX_RECOVERY_KEY="${config.sops.placeholder.matrix_recovery_key}"
          MATRIX_ALLOWED_USERS="${config.sops.placeholder.matrix_owner}"
          MATRIX_ALLOWED_ROOMS="${config.sops.placeholder.matrix_room}"
          MATRIX_HOME_ROOM="${config.sops.placeholder.matrix_room}"
          MATRIX_REQUIRE_MENTION=false
          MATRIX_REACTIONS=false
          MATRIX_AUTO_THREAD=false
          MATRIX_MAX_MEDIA_BYTES=20971520
        '';
        mode = "0400";
      };

      templates."hermes.env" = {
        content = ''
          DEEPSEEK_API_KEY="${config.sops.placeholder."hermes_api_key"}"
        '';
        owner = "hermes";
        group = "hermes";
        mode = "0400";
      };

      # Persona file: hermes-agent's preStart installs it into HERMES_HOME.
      templates."SOUL.md" = {
        content = config.sops.placeholder."hermes_soul";
        owner = "hermes";
        group = "hermes";
        mode = "0400";
        restartUnits = [ "hermes-agent.service" ];
      };

      # Skill body: preStart installs it as skills/workbench/SKILL.md.
      templates."workbench.md" = {
        content = config.sops.placeholder."workbench";
        owner = "hermes";
        group = "hermes";
        mode = "0400";
      };
    };
  };
}
