---
name: tsconnect
description: Reaches the other machines in the user's Tailscale tailnet (Raspberry Pi, NAS, PCs, other servers) from this machine over SSH with the tsconnect CLI - checks that a machine is reachable, reads its state and configuration, runs commands, copies files or a consistent copy of a SQLite database to analyze here, checks a service's certificate, registers new machines. Use it when the user says "connect to the raspberry/the pi/the nas/<machine>", "go to <machine> and check...", "get the db from <machine>", "check the configuration of <machine>", "add a machine to tsconnect", or types /tsconnect.
---

# tsconnect

A single executable, **always with its absolute path** (the skill runs from any cwd):

```bash
${CLAUDE_SKILL_DIR}/tsconnect <command>
```

Below, `tsconnect` stands for that path. Known machines are in `hosts.toml` (alias →
name in the tailnet, SSH user, purpose, ports, notes) and every remote access is
recorded in `state/log.jsonl`, both in the data folder: `~/.config/tsconnect/`, or the
folder `tsconnect doctor` names. Details and installation: the project README,
https://github.com/downlevel/tsconnect.

| Command | What it does |
|---|---|
| `doctor` | checks the local setup (Tailscale, tag, shields-up, key, registry) |
| `status` | machines visible in the tailnet, online state, Tailscale key expiry |
| `hosts` | registered machines, with state and purpose |
| `check HOST` | Tailscale ping, SSH port, login, system, user, passwordless sudo |
| `run HOST [--sudo \| --sudo-user U] [--timeout S] -- COMMAND` | runs a command |
| `pull HOST PATH DEST [--sudo...]` | copies a file or a folder (tar over SSH) into the DEST folder |
| `sqlite HOST DB DEST [--sudo...]` | consistent copy of a SQLite DB (backup API), with an integrity check |
| `tls HOST PORT` | certificate served on the port, and which Tailscale names it covers |
| `install-watch HOST` | installs `tsconnect-watch` on the machine (live mode, needs full sudo) |
| `key` | creates/shows the dedicated SSH key and the `authorized_keys` line |
| `add ALIAS [--user U --existing] [--tailscale NAME] [--purpose ...] [--ports 8443] [--allow CMD] [--sqlite-db DB --sqlite-owner U] [--sudo-full]` | registers a machine and prints the block to paste there |
| `helper` | prints the `sqlite-snapshot` script |
| `watch-script` | prints the `tsconnect-watch` script, to install it by hand |
| `acl` | ACL rules to paste into the Tailscale policy, generated from hosts.toml |

## 1. First things first

1. `tsconnect doctor`. If Tailscale is missing or not connected on this machine, **do
   not install it or run `tailscale up` without asking**: propose the steps in the
   README (§ Installation) and wait for the user's yes. The user does the login by
   opening the link.
2. `tsconnect hosts`. If the requested machine is not there, see § 4.
3. `tsconnect check HOST` before the first `run` of the session: it tells right away
   whether the problem is the tailnet, the ACL, the remote firewall or the key.

## 2. Golden rule: read-only without asking

Without confirmation you may use: `status`, `hosts`, `check`, `tls`, `pull`, `sqlite`,
and `run` with commands **that read** (`cat`, `ls`, `systemctl status`, `journalctl`,
`ufw status`, `df`, `ss -tlnp`, `sqlite3 -readonly`...), also with `--sudo` when
permissions require it.

Before any command that **changes** the remote machine (installing/upgrading packages,
writing or deleting files, `systemctl restart/enable`, changing firewall, users,
crontab, configuration, `tailscale set/up`, rebooting) **stop and ask**, stating the
exact command and the machine. A yes covers that command, not the next ones. If unsure
whether a command writes, treat it as a change.

## 3. Data copied from the machines

- Put copies (`pull`, `sqlite`) in the **session scratchpad folder**, never inside a
  repo or in `/tmp`. When the analysis is done, delete them and tell the user.
- They are often personal data (expenses, documents, logs): do not send them to
  external services, do not publish them in artifacts unless the user asks.
- For SQLite DBs always use `sqlite`, never `pull` of the `.db` file: with the database
  in use (WAL) a file copy can be inconsistent. Then open the copy read-only
  (`sqlite3 -readonly` or `file:...?mode=ro` in Python).
- If a specific user is needed to read the DB (e.g. the service that owns it):
  `--sudo-user USER`; it requires passwordless sudo on the machine (`check` shows it).

## 4. Adding a machine

1. `tsconnect status` to see the exact name in the tailnet.
2. Ask the user for the machine's purpose and **the sudo level** (see README § Adding a
   machine to reach): none (default), limited to exact commands (`--allow`,
   `--sqlite-db/--sqlite-owner`) or full (`--sudo-full`). Recommend the minimum needed
   for the stated purpose and explain the risk of full sudo: whoever got into this
   machine would get that one too.
3. `tsconnect add ALIAS ...` prints a block to paste **on the remote machine** as a
   user with sudo: the user runs it, you do not have access yet. Recommend pasting it
   whole (broken lines = skipped steps). The sudo rules are checked with `visudo -cf`
   before being installed.
4. If the tailnet uses the tag: `tsconnect acl` prints the updated policy to apply in
   the console (https://login.tailscale.com/admin/acls). The user does this.
5. `tsconnect check ALIAS`: it also shows what the user can do with sudo.

If a task needs a permission the remote user does not have (`sudo: a password is
required`, `Permission denied`): **do not look for workarounds**. Say which command
would be needed and propose to the user how to widen the permissions (a rule in
`/etc/sudoers.d/` on the machine, then `sudo` in `hosts.toml`), or to run it themselves.

## 5. Live mode

If the machine has `live = true` in `hosts.toml`, everything you run appears in real
time on its screen, if the user has `tsconnect-watch` open. Consequences:
- the user may be watching, or recording a demo: readable commands, one purpose per
  command, no endless one-liners when two clear ones will do;
- do not show secrets on screen (always true, even more so here): no `cat` of `.env`
  or keys, filter the output at the source;
- `sqlite` and `pull` only show up as a one-line summary, without the data.

Installing `tsconnect-watch` (`install-watch`) is a change to the machine: ask first.

## 6. Common errors

- `port 22: NOT reachable` → Tailscale ACL without the port for this machine's tag
  (`tsconnect acl`), or the remote firewall (e.g. ufw opening 22 only on `tailscale0`:
  that is fine, but it must open it).
- `Permission denied (publickey)` → key not in the remote user's `authorized_keys`.
- `sudo: a password is required` → the command is not among those allowed to the
  remote user (`check` lists them): see § 4, last paragraph.
- `REMOTE HOST IDENTIFICATION HAS CHANGED` → do **not** delete the line from
  `state/known_hosts` (in the data folder) yourself: report it to the user (reinstalled machine, or a problem).
- A machine's Tailscale key shows as expiring or expired in `status` → warn the user:
  key expiry must be disabled in the console, otherwise the machine disappears.

Do not print secrets found on the machines (`.env` files, keys, tokens): if a command
would show them, filter it or just say they are there.
