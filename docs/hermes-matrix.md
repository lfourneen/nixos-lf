# Hermes over Matrix

English | [Simplified Chinese](CN/hermes-matrix_CN.md) | [Network guides](README.md)

Connect your phone to Tailscale to chat with Hermes in a private encrypted room using Element X. For a new installation, follow [initial deployment](#initial-deployment) to create the accounts and room.

Hermes accepts messages only in **mode B**. Use the regular proxy switch to enter B and check readiness with `proxy-control status`. The gateway waits for both databases to be ready. Switching to direct mode A or protective mode C closes the connection, as does invalid or missing state or an expired proxy authorization for this boot.

## Main gateway and access

`hermes-agent.service` runs as `hermes` with `/var/lib/hermes/.hermes` and `/var/lib/hermes/workspace`. It loads `SOUL.md` from SOPS at startup and uses the existing memory, user profile, sessions and skills. Matrix starts a separate conversation in the same profile. Leaving B stops the messaging gateway and its built-in scheduler. The local CLI remains available.

**The phone can use the main gateway’s terminal, file access and MCP tools.** Verify both participants and their devices. **End-to-end encryption ends at the bot.** Hermes can store conversations and attachments and send decrypted content, memories and tool results to the model provider. Keep credentials out of chat and avoid executing untrusted attachments.

## Manage phone access from the computer

Run `matrix-off` in Brush to close Matrix HTTPS access and disconnect ongoing phone requests, even during a Tailscale coordination outage. The setting survives reboots and proxy mode changes. While mode B remains authorized, the local gateway, scheduler and tasks already handed to Hermes keep running. Leave mode B to stop the gateway as well.

| Brush command | What it does |
| --- | --- |
| `matrix-status` | Shows the B lease, phone access setting, service states and coordination status. |
| `matrix-doctor` | Also matches the login and device addresses, then reports phone connectivity, recent activity, HTTPS mapping and Funnel status. |
| `matrix-off` | Closes phone access locally and leaves other Tailscale services and device permissions intact. |
| `matrix-on` | Reopens access with a valid B lease, online coordination and a matching device. Confirm the HTTPS mapping and check that Funnel is off with `matrix-doctor`. |

From other shells, use `hermes-matrix status`, `sudo hermes-matrix doctor`, `sudo hermes-matrix off` or `sudo hermes-matrix on`. The phone can be asleep as long as it still matches a device in the local network map.

An active phone can still be using [cached access rules](https://tailscale.com/docs/reference/coordination-server-down). Online status alone cannot confirm that a specific revocation has reached this computer. Run `matrix-off` before revoking a Tailscale device and its Element session. Verify the updated policy and denial of the old device before reopening access.

## Local access limits

The [Matrix module](../system/programs/hermes/matrix/matrix.nix) confines the Conduit server to `127.0.0.1:6167` inside a private network namespace. For phone connections over Tailscale Serve, the filter checks the Tailscale login, source address and HTTPS host. On the host, the same loopback address accepts only version queries and authenticated requests from the bot.

The phone can send and redact the two participants’ encrypted messages in the designated room. Room encryption and permissions are protected, while registration, federation, public directories, invitations and new rooms are disabled. Attachments use the local media repository with a **20 MiB** limit per item. The encrypted message carries the filename and original media type. Matrix blocks push gateways, remote media and URL previews while Hermes retains its own network tools.

## Change the Hermes display name and avatar

Once mode B is ready, run one of these commands from your regular desktop account. Each option preserves the other field when used alone.

```sh
sudo hermes-matrix-profile --picture "$HOME/Pictures/hermes.png"
sudo hermes-matrix-profile --name "Hermes"
sudo hermes-matrix-profile --name "Hermes" --picture "$HOME/Pictures/hermes.png"
```

The command updates the bot account through a private local socket. It preserves the account ID, device, room and SOUL.

- Display names support Chinese, Japanese and Korean. The limit is **32 Unicode code points** after NFC normalization.
- Choose a readable local static PNG, JPEG or WebP of up to **20 MiB and 36 megapixels**. The image decoder runs as the invoking user. It corrects orientation, strips metadata and saves a proportional PNG up to 512 pixels on the longest side.
- In a terminal, the command prompts again for each invalid field. At the prompt, enter a path without quotes. Paths starting with `~/` use your home directory. Press Enter on an empty line to cancel the entire update. Noninteractive use returns an error immediately for invalid input.

Conduit stores the name and processed picture in `/persist/var/lib/matrix-conduit`. You can move the original after success. Future changes need no rebuild or restart. Open the existing room in Element X and allow time to sync. The server can read profile data. Old avatars can remain in the media store and backups.

## Initial deployment

1. Enable MagicDNS and HTTPS at [Tailscale DNS](https://login.tailscale.com/admin/dns). A certificate publishes the full machine name in [certificate transparency logs](https://tailscale.com/docs/how-to/set-up-https-certificates). Choose a non-sensitive name and keep it stable. Matrix IDs bind to it. Check `tailscale serve status` and `tailscale funnel status` for existing configurations. Resolve conflicts manually without resetting other services.
2. Use [grants](https://tailscale.com/docs/reference/syntax/grants) to limit workstation TCP 443 to the phone's Tailscale IPv4 and IPv6 addresses. Remove overlapping broad permissions after accounting for other services. Grants add together. Keep the phone user-owned so Serve can supply its login identity. Keep Funnel off and do not open public ports 443 or 6167.
3. Preserve the encrypted `system/secrets/matrix-secrets.yaml`. Only on a fresh deployment, run [bootstrap.py](../system/programs/hermes/matrix/bootstrap.py) with the installed Hermes Python environment and the pinned Conduit executable. Test without `--create` first. Use `--create` with B and HTTPS available. If the same account has multiple Android devices, pass `--phone <short MagicDNS name>` once per device to authorize. Omitting this option requires exactly one eligible device. The script refuses to overwrite an existing file. The isolated provisioner creates a separate first administrator, then an ordinary owner and bot, using only loopback and a private memory filesystem.
4. Run `nixos-rebuild build --flake .#lfour --max-jobs 1 --cores 2`. Review the result before using the [normal deployment procedure](operations.md). After the first approved switch, check `proxy-control status` for ready B. Run these commands once with an unused Conduit directory and no existing Matrix device directory.

```sh
sudo systemctl start matrix-seed-conduit.service matrix-seed-hermes.service
sudo systemctl start matrix-mode-gate.service
```

If only one seed fails, check which directory is still empty and retry only that unit. Preserve any nonempty database for recovery. A path watch handles mode changes and a timer reconciles every 30 seconds.

## Switching VPN clients on one phone

Use the official Tailscale app when you only need tailnet access. To use a proxy at the same time, disconnect the official app's VPN, enable Tailscale in FlClash under [Tools → Advanced configuration → Tailscale](https://github.com/concord-net/FlClash/issues/3270) and sign in to the same tailnet. No subscription script is needed.

Tailscale treats the two clients as separate devices. To switch between them, grant each device's IPv4 and IPv6 addresses access to TCP 443 on the computer and register both identities in Matrix. You can then keep the same Element X session when switching clients.

For an existing deployment, edit `matrix_policy` with SOPS. Put each device's `login` and complete `addresses` list in a separate object in the `devices` array. Preserve the other fields. The legacy top-level `login` and `addresses` still work alone. Combining them with `devices` is invalid. After switching, confirm that `matrix-ingress` reloaded its credentials. Run `matrix-doctor` to check each device in policy order. With a valid B lease and online coordination, `matrix-on` requires at least one exact, unexpired device match in the network map. Turning access off with `matrix-off` closes both paths. Grant [Moonlight streaming ports](operations.md#remote-desktop) separately.

## Pairing and checks

Connect the phone to the same tailnet. Get the machine name with `tailscale status --json | jq -r '.Self.DNSName | rtrimstr(".")'`. Open the HTTPS address with `/_matrix/client/versions` appended. Expect JSON. Resolve certificate warnings before continuing.

In Element X choose a custom homeserver and enter the HTTPS root URL. Retrieve `matrix_owner` and `matrix_owner_password` through your trusted local password manager workflow. Open the existing two-person room. Match its ID against `matrix_room` and check membership and encryption. Compare the `HERMES01` device of `matrix_user_id` against `matrix_fingerprint` through a separate trusted channel. A self-signed device alone does not prove mutual verification. If an interactive emoji exchange is unavailable, leave the device marked unverified and keep encryption requirements intact. Once identity is confirmed, send `ping` and check both messages for encryption.

```sh
proxy-control status
systemctl status matrix-conduit matrix-ingress matrix-serve hermes-agent
tailscale serve status
tailscale funnel status
ss -tlnp '( sport = :443 or sport = :6167 )'
sudo -u hermes jq -er --arg pid "$(systemctl show hermes-agent -p MainPID --value)" 'select((.pid|tostring) == $pid) | .platforms.matrix.state' /var/lib/hermes/.hermes/gateway_state.json
```

The last command checks the current process ID and should print `connected` in mode B. If it prints nothing, check the gateway and database status. Serve should be limited to your tailnet with no public Funnel mapping. Port 6167 should listen only on `127.0.0.1`, while userspace Serve may be absent from `ss`.

Repeat the versions request off the tailnet and from an unauthorized device. Neither should receive version data. An HTTP 403 means the request reached the application, so review your Tailscale grants.

## Renewing device keys and replacing a phone

Check both machines monthly and before travel at [Machines](https://login.tailscale.com/admin/machines). Plan to reauthenticate two weeks before expiry. Dates ending in `Z` use UTC. Verify missing timestamps in the console.

```sh
tailscale status --json | jq '[.Self, (.Peer[] | select(.OS=="android"))] | map({HostName,Online,KeyExpiry})'
```

- **Workstation.** From its physical console use `sudo tailscale up --force-reauth` and follow the [key expiry guide](https://tailscale.com/docs/features/access-control/key-expiry). Connectivity may drop. Avoid running this over your only remote connection. If current settings must be restated, preserve them and avoid `--reset`.
- **Phone.** Reauthenticate the same account in the app and reconnect the VPN. Handle one device at a time. Recheck expiry, addresses, DNS name and the versions endpoint. Retain device expiry. Renewing a Tailscale device does not require recreating Matrix credentials.
- **Replacement or lost phone.** Revoke every Tailscale node on the old phone and its Element session first. Verify the replacement login and both addresses. Update grants and the corresponding entries in `matrix_policy.devices` with SOPS, preserving other fields. Build and review before switching. Restart `matrix-ingress` and reconcile the gate. Check that the old device is denied. Changing `matrix_domain` alone cannot migrate a homeserver.
- **TLS.** [Tailscale Serve](https://tailscale.com/docs/features/tailscale-serve) manages its certificates. Check time, MagicDNS, HTTPS and the hostname before troubleshooting Element. Do not export the TLS key or disable verification.

## Backup and recovery

Leave B using the regular switch and verify all Matrix units and the socket have stopped. Pause local CLI writes. Make a paired, encrypted offline backup of `/var/lib/matrix-conduit` including media and `/var/lib/hermes` including memories, workspace and `.hermes/platforms/matrix/store/crypto.db`. Preserve ownership, modes and SQLite sidecar files. Keep the SOPS ciphertext, offline Age identity and personal Element recovery key separately. The bot's `matrix_recovery_key` supports cross-signing and cannot recover all history on its own. The initial seeds predate chat history.

Rehearse recovery in isolation. Restore matching database snapshots, server identity and SOPS version with services stopped. Verify `root:hermes 0750` on `/var/lib/hermes` and `hermes:hermes 0700` on its `.hermes` subdirectory. Restore B and check device fingerprints and older encrypted messages. If bot credentials leak, revoke the affected session, close access and rotate the device through a trusted local workflow. Replace the token, device ID, fingerprint, recovery key and `matrix_policy.token_hash` together before reopening. Keep secrets out of arguments, logs and chat.
