<p align="center"><img src="docs/mark.png" alt="tsconnect logo" width="120"></p>

# tsconnect — let Claude reach your Linux machines, safely

**Website: <https://downlevel.github.io/tsconnect/>**

tsconnect is a [Claude Code](https://docs.claude.com/en/docs/claude-code/overview)
skill that gives Claude access to any Linux machine in your
[Tailscale](https://tailscale.com) network: cloud servers, VPSes, workstations, home
servers, a NAS or a Raspberry Pi.
Ask in plain words and Claude checks them, reads logs and configuration, runs
commands and pulls a consistent copy of a SQLite database to analyze. You decide what
it may do on each machine, and it asks before changing anything.

Under the hood the skill drives `tsconnect`, a small CLI (Python 3.11+ standard
library only, plus `tailscale`, `ssh`, `tar` and `openssl`) that you can also use by
hand or from any other agent.

## What you can ask Claude

Once a machine is registered, you talk about it by name:

- *"Is everything OK on the production server?"*: disk space, load, failed services, recent errors.
- *"Why did myapp crash last night?"*: service status and logs around that time.
- *"Get the database from the Pi and tell me how many expenses I added this month."*:
  a consistent copy, opened read-only, deleted afterwards.
- *"Is the firewall on the new VPS set up right?"*, *"Is the certificate on port 8443 about
  to expire?"*
- *"Add my new server to tsconnect"*: Claude asks what it is for and how much access to
  give, then prints the block to paste on it.

Or type `/tsconnect`.

## How Claude stays within bounds

The limits live in two places.

**Rules the skill gives Claude** (`skills/tsconnect/SKILL.md`):
- **Read freely, ask before changing anything.** Installing, restarting, editing
  configuration: Claude stops and asks, naming the exact command and machine. A yes
  covers that command only.
- **No workarounds.** If a permission is missing, Claude says which rule would be
  needed instead of trying another way in.
- **Copied data stays private.** Copies go to the session scratchpad, are opened
  read-only and deleted afterwards; secrets found on the machines are never printed.

**Permissions the machines enforce**, whatever the agent tries:
- a dedicated user and SSH key, valid only from Tailscale addresses;
- sudo rules you choose per machine (none, a list of exact commands, or full), checked
  with `visudo` and enforced by the machine itself;
- only the ports you list are open to the machine Claude runs on, and nothing in the
  tailnet can connect back to it.

With **live mode** you can also watch, on the remote machine's screen, every command
Claude runs there, in real time (see [Live mode](#live-mode-see-on-the-machine-what-is-happening)).

## Under the hood: design, and why

- **Plain SSH with a dedicated key** (`~/.ssh/tailscale_connect_ed25519`), carried over
  the Tailscale network. It works on any machine running sshd, does not depend on
  Tailscale SSH rules (in `check` mode they would ask for a browser login and block
  automation), and can be revoked without touching any other key.
- **The key only works from the Tailscale network.** Its `authorized_keys` line carries
  `from="100.64.0.0/10,fd7a:115c:a1e0::/48"`: whoever stole it could not use it from
  the Internet.
- **The connecting machine joins with an ACL tag** (`tag:vps`). The policy opens to it
  only the ports listed in `hosts.toml`. A machine exposed to the Internet, such as a
  VPS, should not see your whole network.
- **`--shields-up`**: no machine in the tailnet can open connections to the connecting
  machine. None are needed, since connections only ever start from it.
- **`--accept-dns=false`**: Tailscale leaves the system DNS alone. `tsconnect` resolves
  machine names itself by reading `tailscale status --json`.
- **Never interactive** (`BatchMode`, timeouts, stdin closed): an agent cannot answer a
  password prompt, so it must get a clear error instead of hanging.
- **Every access is logged** in `~/.config/tsconnect/state/log.jsonl`: which machine, which command, when.
- **Host keys are pinned on first connection** (`accept-new`) in a separate
  `state/known_hosts`. If a key later changes, the connection is refused.

## Installation

Install it on the machine where Claude Code runs (a VPS, a home server...), with one
command (Claude Code 2.1.292 or later):

```bash
claude plugin install tsconnect --marketplace downlevel/tsconnect
```

or, inside a Claude Code session, `/plugin install tsconnect --marketplace downlevel/tsconnect`.
Update it with `claude plugin update tsconnect@tsconnect`.

That installs the skill and the CLI. What stays on this machine, and survives updates,
lives in `~/.config/tsconnect/` (`$XDG_CONFIG_HOME/tsconnect`): `hosts.toml`, written by
`tsconnect add`, and `state/` (pinned host keys, access log). The SSH key is
`~/.ssh/tailscale_connect_ed25519`. Then set up Tailscale (below) and ask Claude to
*"create the tsconnect key and run tsconnect doctor"*: the checklist shows what is left.

### Without the plugin system

To run the CLI by hand too, or on an older Claude Code, clone the repo and link the
skill folder; a `git pull` then updates both:

```bash
git clone https://github.com/downlevel/tsconnect.git ~/tsconnect
mkdir -p ~/.claude/skills
ln -s ~/tsconnect/skills/tsconnect ~/.claude/skills/tsconnect
~/tsconnect/tsconnect key
```

Installs from before this layout, with `hosts.toml` next to the script, keep using that
folder: nothing to migrate. To move to `~/.config/tsconnect/`, move `hosts.toml` and
`state/` there.

### Tailscale on Debian or Ubuntu

```bash
. /etc/os-release
curl -fsSL https://pkgs.tailscale.com/stable/$ID/$VERSION_CODENAME.noarmor.gpg \
  | sudo tee /usr/share/keyrings/tailscale-archive-keyring.gpg >/dev/null
curl -fsSL https://pkgs.tailscale.com/stable/$ID/$VERSION_CODENAME.tailscale-keyring.list \
  | sudo tee /etc/apt/sources.list.d/tailscale.list
sudo apt-get update && sudo apt-get install -y tailscale
```

For other systems see https://tailscale.com/download.

### Policy (ACL) in the Tailscale admin console, before logging in

`tailscale up --advertise-tags=tag:vps` only works if the tag already exists in the
policy. At https://login.tailscale.com/admin/acls add the rules printed by
`tsconnect acl`: `tagOwners`, `hosts` and the `grants` (current policy syntax).
The grants **replace** the default `src: *` → `dst: *` grant, which would give the
VPS access to everything.

### Login

```bash
sudo tailscale up --hostname=<name> --advertise-tags=tag:vps --shields-up --accept-dns=false
```

The command prints a link that the tailnet owner must open and approve. A tagged
device has no key expiry.

Check everything with `tsconnect doctor`.

## Adding a machine for Claude to reach

The easiest way is to ask Claude: *"add my new server to tsconnect"*. It asks what the
machine is for and which sudo level to give, recommends the minimum, and runs
`tsconnect add` for you; you paste the printed block on the machine. The steps below
are what happens, if you prefer to do it yourself.

Every machine is added the same way. Only what the user may do with sudo changes, and
that is decided case by case.

**Always the same**
1. Tailscale installed on the machine and joined to the same tailnet.
2. A dedicated user (`tsconnect`) with no password, in the `adm` and `systemd-journal`
   groups to read logs, whose key is accepted only from Tailscale addresses. Or an
   existing user (`--existing`).
3. A grant in the Tailscale policy for the machine's ports (`tsconnect acl`).
4. An entry in `hosts.toml`, written by `tsconnect add`.

**Decided case by case: sudo**

| Level | `add` options | What can be done from here |
|---|---|---|
| none (default) | — | read what a normal user can read: disk space, processes, services, logs, non-restricted files; run scripts in its own home |
| limited | `--allow '[USER:]/path/command args'` (repeatable), `--sqlite-db PATH --sqlite-owner USER` | additionally, **only** the listed commands, with those exact arguments |
| full | `--sudo-full` | everything: install, restart, change configuration |

The limit is enforced by the remote machine, not by the agent. The skill's rule "read
freely, ask before changing anything" applies at every level. With full sudo, though,
that rule is only behavioral: whoever got into the VPS would own the machine.

```bash
tsconnect status                                     # exact name in the tailnet
tsconnect add nas --purpose "Home NAS" --ports 5000 \
    --allow "/usr/sbin/ufw status verbose"
# paste the printed block on the remote machine, as a user who already has sudo
tsconnect acl                                        # updated policy with the new ports
tsconnect check nas                                  # also shows what it can do with sudo
```

The printed block creates the user, authorizes the key, installs `sqlite-snapshot` if
needed and writes the sudo rules to `/etc/sudoers.d/`. The rules are checked with
`visudo -cf` **before** being installed: a broken sudoers file can lock everyone out
of sudo.

To widen the permissions of a machine already registered, edit its file in
`/etc/sudoers.d/` on the machine, then `sudo` in `hosts.toml`.

The remote machine needs sshd reachable from `tailscale0`, and `python3` for `sqlite`.
The printed block is written for Linux (`useradd`, `getent`, the `adm` and
`systemd-journal` groups); other systems are not tested.
Without passwordless sudo for the requested command, `tsconnect` stops with an error
instead of asking for a password.

### Example: a Raspberry Pi with a web app and its database

```bash
tsconnect add homeserver --purpose "Home server" --ports 8443 \
    --allow "/usr/sbin/ufw status" --allow "/usr/sbin/ufw status verbose" \
    --sqlite-db /var/lib/myapp/app.db --sqlite-owner myapp
```

Port 8443 is for `tsconnect tls homeserver 8443`. The database is copied with
`tsconnect sqlite homeserver /var/lib/myapp/app.db DEST --sudo-user myapp`.

## Live mode: see on the machine what is happening

With `live = true` in a machine's entry in `hosts.toml`, every command Claude (or you)
runs from here is shown **on the remote machine**, in real time: a header with the
time, the output, and the outcome in green or red with its duration. Useful to keep an
eye on what the agent does, or for a demo with the two consoles side by side.

```bash
tsconnect install-watch homeserver    # installs /usr/local/bin/tsconnect-watch (needs full sudo)
# or, by hand on the machine: tsconnect watch-script > tsconnect-watch, then install it
```

On the remote machine:

```bash
tsconnect-watch        # from now on
tsconnect-watch -a     # including history
```

How it works: every remote command goes through a small bash wrapper that copies its
output to `~/.tsconnect/live.log` of the `tsconnect` user. Nothing changes for the
caller: stdout and stderr stay separate and the exit code is the command's own.
- Binary copies (`sqlite`, `pull`) only show up as a one-line summary: the data never
  goes through the log or the screen.
- The log is readable only by `tsconnect` and root (`tsconnect-watch` uses sudo if
  needed). It empties itself past 5 MB.
- Every command also leaves a line in the journal: `journalctl -t tsconnect`.
- Turn it off for a machine by removing `live = true`, or for a single command with
  `TSCONNECT_LIVE=0`.

**Before recording a demo:** tailnet names and IPs, users, paths and command output all
appear on screen. Prepare commands chosen for the purpose.

## Using the CLI directly

Claude runs these commands for you, but you can run them yourself too. See
`tsconnect --help` and the table in `skills/tsconnect/SKILL.md`. The remote command for `run`
always goes after `--`:

```bash
tsconnect run homeserver -- systemctl status myapp --no-pager
tsconnect run homeserver --sudo -- ufw status verbose
tsconnect sqlite homeserver /var/lib/myapp/app.db ./app.db --sudo-user myapp
tsconnect tls homeserver 8443
```

Environment variables: `TSCONNECT_HOSTS` (path of `hosts.toml`), `TSCONNECT_STATE`
(state folder; both default to `~/.config/tsconnect/`), `TSCONNECT_KEY` (SSH key),
`TSCONNECT_LIVE` (`0`/`1`, overrides `live`).

## Tests

```bash
python3 -m unittest discover -s tests
```

## License

MIT, see `LICENSE`.
