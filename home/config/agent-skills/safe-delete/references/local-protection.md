# Local deletion protections

In this reference, `~` refers to the current user's home directory. File permissions, immutable flags, and client sandboxes can impose further restrictions.

## Immutable files

The local home guard sets the immutable flag on existing files that match these paths by default.

- `~/.ssh/id_*`
- `~/.ssh/config`
- `~/.ssh/authorized_keys`
- `~/.config/sops/age/keys.txt`

The flag restricts modification, renaming, and deletion for all clients, even inside writable directories such as `~/.config`. The policy applies to configured targets individually. Newly created matching files pick up the flag the next time the rules run.

Use `lsattr -d -- "$target"` to check for `i`. The immutable flag on a directory restricts changes to its entries. Check individual files for their own flags.

`home-guard lock` and `home-guard unlock` apply to every configured target. All subcommands, including `status`, invoke sudo when run as a regular user. Use `lsattr` to inspect flags. Obtain the corresponding authorization before clearing protection.

## Trash behavior

Interactive Brush aliases `rm` to `trash-put`. Call `trash-put` explicitly when trashing an item.

The home trash usually lives at `${XDG_DATA_HOME:-$HOME/.local/share}/Trash`. The `files` directory holds trashed items and `info` holds recovery metadata. Other mounts may use their own trash directories. Use `trash-list` to check records.

## Read-only diagnostics

Set `target` to the verified absolute path and inspect the effective permissions.

```bash
ls -ld -- "$target"
id
lsattr -d -- "$target"
findmnt -T "$target"
```

`Permission denied` and `Operation not permitted` can have different causes. Check ACLs and the client's sandbox if needed. The sandbox's view of mounts can differ from the host's. Record facts that could not be confirmed and use the active client's permission mechanism.
