#!/usr/bin/env bash
set -euo pipefail

if [ "$(id -u)" -ne 0 ]; then
    printf '%s\n' 'tpm2-enroll: run as root' >&2
    exit 1
fi

if [ ! -e /dev/tpmrm0 ]; then
    printf '%s\n' 'tpm2-enroll: no TPM2 device at /dev/tpmrm0' >&2
    exit 1
fi

if [ "$#" -eq 0 ]; then
    set -- /dev/disk/by-partlabel/disk-main-nixos /dev/disk/by-partlabel/disk-main-swap
fi

# systemd-cryptenroll considers a token with the same PCR policy "already
# enrolled" and does nothing, even when that token can no longer be unsealed
# (e.g. after a TPM reset). Remove the stale tokens first so a fresh sealed
# key is always written.
drop_stale_tpm2_tokens() {
    local device=$1 entry token_id keyslot
    local -a tokens=()
    mapfile -t tokens < <(LC_ALL=C cryptsetup luksDump "$device" | awk '
        /^Tokens:/ { in_tokens = 1; next }
        in_tokens && /^[^[:space:]]/ { in_tokens = 0 }
        in_tokens && $2 == "systemd-tpm2" { id = $1; sub(/:$/, "", id); next }
        in_tokens && /Keyslot:/ { print id, $2; id = "" }
    ')
    for entry in "${tokens[@]}"; do
        read -r token_id keyslot <<< "$entry"
        printf 'Removing stale systemd-tpm2 token %s (keyslot %s) from %s\n' \
            "$token_id" "${keyslot:-?}" "$device"
        cryptsetup --batch-mode token remove --token-id "$token_id" "$device"
        if [ -n "$keyslot" ] && ! cryptsetup --batch-mode luksKillSlot "$device" "$keyslot"; then
            printf 'tpm2-enroll: could not remove old keyslot %s, continuing\n' "$keyslot" >&2
        fi
    done
    if LC_ALL=C cryptsetup luksDump "$device" | grep -q 'systemd-tpm2'; then
        printf 'tpm2-enroll: %s still has a systemd-tpm2 token after cleanup\n' "$device" >&2
        exit 1
    fi
}

pcrs="${TPM2_PCRS:-}"
tpm_args=(--tpm2-device=auto)
if [ -n "$pcrs" ]; then
    tpm_args+=(--tpm2-pcrs="$pcrs")
else
    printf '%s\n' 'No PCR binding: any OS booted on this machine can unseal the volume.'
fi

for device in "$@"; do
    if [ ! -e "$device" ]; then
        printf 'tpm2-enroll: missing %s\n' "$device" >&2
        exit 1
    fi
    if [ -n "$pcrs" ]; then
        printf 'Enrolling %s with PCR %s\n' "$device" "$pcrs"
    else
        printf 'Enrolling %s without PCR binding\n' "$device"
    fi
    drop_stale_tpm2_tokens "$device"
    systemd-cryptenroll --wipe-slot=tpm2 "${tpm_args[@]}" "$device"
    if ! cryptsetup luksDump "$device" | grep -q 'systemd-tpm2'; then
        printf 'tpm2-enroll: %s has no systemd-tpm2 token after enrollment\n' "$device" >&2
        exit 1
    fi
done
