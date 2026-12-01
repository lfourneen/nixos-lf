{ ... }:

{
  # Persistent journal, bounded by size, retention and rate limit.
  services.journald.settings.Journal = {
    Storage = "persistent";

    # Total on disk
    SystemMaxUse = "512M";

    # Rotate per file
    SystemMaxFileSize = "64M";

    # Auto-expire old entries
    MaxRetentionSec = "1week";

    # Cap the /run (tmpfs) journal
    RuntimeMaxUse = "256M";

    # Per-service flood protection
    RateLimitIntervalSec = "30s";

    RateLimitBurst = 1000;
  };
}

