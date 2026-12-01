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
    systemd-cryptenroll --wipe-slot=tpm2 "${tpm_args[@]}" "$device"
    if ! cryptsetup luksDump "$device" | grep -q 'systemd-tpm2'; then
        printf 'tpm2-enroll: %s has no systemd-tpm2 token after enrollment\n' "$device" >&2
        exit 1
    fi
done
