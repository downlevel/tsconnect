import contextlib
import datetime as dt
import io
import subprocess
import importlib.machinery
import importlib.util
import os
import tempfile
import tomllib
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
loader = importlib.machinery.SourceFileLoader("tsconnect", str(ROOT / "tsconnect"))
spec = importlib.util.spec_from_loader("tsconnect", loader)
ts = importlib.util.module_from_spec(spec)
loader.exec_module(ts)

STATUS = {
    "BackendState": "Running",
    "Self": {"HostName": "myvps", "DNSName": "myvps.tail1234.ts.net.", "TailscaleIPs": ["100.64.0.1"]},
    "Peer": {
        "k1": {"HostName": "raspberrypi", "DNSName": "homeserver.tail1234.ts.net.",
               "TailscaleIPs": ["100.100.1.2", "fd7a:115c:a1e0::2"], "Online": True,
               "KeyExpiry": "2027-05-01T10:00:00Z"},
        "k2": {"HostName": "laptop", "DNSName": "laptop.tail1234.ts.net.",
               "TailscaleIPs": ["100.100.1.3"], "Online": False},
    },
}


class Resolution(unittest.TestCase):
    def test_finds_by_name_magicdns_hostname_and_ip(self):
        for name in ("homeserver", "HomeServer", "raspberrypi", "homeserver.tail1234.ts.net", "100.100.1.2"):
            self.assertEqual(ts.find_peer(STATUS, name)["HostName"], "raspberrypi", name)

    def test_unknown_name(self):
        self.assertIsNone(ts.find_peer(STATUS, "nas"))

    def test_prefers_ipv4(self):
        self.assertEqual(ts.ip_of(STATUS["Peer"]["k1"]), "100.100.1.2")


class KeyExpiry(unittest.TestCase):
    now = dt.datetime(2027, 4, 1, tzinfo=dt.timezone.utc)

    def test_disabled(self):
        self.assertEqual(ts.key_expiry(STATUS["Peer"]["k2"], self.now), "disabled")

    def test_future(self):
        self.assertEqual(ts.key_expiry(STATUS["Peer"]["k1"], self.now), "2027-05-01 (in 30 days)")

    def test_expired(self):
        later = dt.datetime(2027, 6, 1, tzinfo=dt.timezone.utc)
        self.assertTrue(ts.key_expiry(STATUS["Peer"]["k1"], later).startswith("EXPIRED"))


class RemoteCommand(unittest.TestCase):
    def test_single_string_passes_through(self):
        self.assertEqual(ts.remote_command(["ls -la | head"]), "ls -la | head")

    def test_arguments_are_quoted(self):
        self.assertEqual(ts.remote_command(["ls", "a b"]), "ls 'a b'")

    def test_sudo_user_with_shell_line(self):
        self.assertEqual(ts.remote_command(["df -h | head"], sudo_user="myapp"),
                         "sudo -n -u myapp sh -c 'df -h | head'")

    def test_sudo_with_arguments_runs_directly(self):
        # must match a sudoers rule such as '/usr/sbin/ufw status verbose'
        self.assertEqual(ts.remote_command(["ufw", "status", "verbose"], sudo=True), "sudo -n ufw status verbose")
        self.assertEqual(ts.remote_command(["/usr/local/bin/sqlite-snapshot", "/var/lib/x.db"], sudo_user="myapp"),
                         "sudo -n -u myapp /usr/local/bin/sqlite-snapshot /var/lib/x.db")


class DataDir(unittest.TestCase):
    def test_defaults_to_config_folder(self):
        with tempfile.TemporaryDirectory() as t:
            root, home = Path(t) / "app", Path(t) / "home"
            root.mkdir()
            self.assertEqual(ts.data_dir(root, {}, home), home / ".config" / "tsconnect")
            self.assertEqual(ts.data_dir(root, {"XDG_CONFIG_HOME": t + "/xdg"}, home), Path(t) / "xdg" / "tsconnect")

    def test_existing_install_keeps_hosts_next_to_script(self):
        with tempfile.TemporaryDirectory() as t:
            root = Path(t)
            (root / "hosts.toml").write_text("")
            self.assertEqual(ts.data_dir(root, {"XDG_CONFIG_HOME": t + "/xdg"}, root), root)


class AddAndAcl(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        d = Path(self.tmp.name)
        ts.HOSTS_FILE = d / "hosts.toml"
        ts.STATE = d / "state"
        ts.KEY = d / "key"
        ts.KEY.write_text("x")
        Path(str(ts.KEY) + ".pub").write_text("ssh-ed25519 AAAA test")

    def tearDown(self):
        self.tmp.cleanup()

    def test_add_writes_valid_toml_and_acl_uses_ip_and_ports(self):
        args = ts.parser().parse_args(["add", "homeserver", "--user", "pi", "--purpose", 'media "server"', "--ports", "8443"])
        self.assertEqual(ts.cmd_add(args), 0)
        conf = tomllib.loads(ts.HOSTS_FILE.read_text())
        self.assertEqual(conf["hosts"]["homeserver"]["ports"], [22, 8443])
        self.assertEqual(conf["hosts"]["homeserver"]["purpose"], 'media "server"')
        acl = ts.acl_snippet(conf, STATUS)
        self.assertEqual(acl["hosts"]["homeserver"], "100.100.1.2")
        self.assertEqual(acl["grants"], [
            {"src": ["autogroup:member"], "dst": ["*"], "ip": ["*"]},
            {"src": ["tag:vps"], "dst": ["homeserver"], "ip": ["tcp:22", "tcp:8443"]},
        ])

    def test_add_rejects_duplicates_and_bad_aliases(self):
        ts.cmd_add(ts.parser().parse_args(["add", "nas", "--user", "admin"]))
        with self.assertRaises(ts.Error):
            ts.cmd_add(ts.parser().parse_args(["add", "nas", "--user", "admin"]))
        with self.assertRaises(ts.Error):
            ts.cmd_add(ts.parser().parse_args(["add", "Home Nas", "--user", "admin"]))

    def test_add_dedicated_user_with_sqlite_and_commands(self):
        argv = ["add", "homeserver", "--purpose", "archive", "--ports", "8443",
                "--allow", "/usr/sbin/ufw status verbose",
                "--sqlite-db", "/var/lib/myapp/app.db", "--sqlite-owner", "myapp"]
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(ts.cmd_add(ts.parse(argv)), 0)
        h = tomllib.loads(ts.HOSTS_FILE.read_text())["hosts"]["homeserver"]
        self.assertEqual((h["user"], h["sudo"], h["sqlite_helper"]), ("tsconnect", "limited", ts.DEFAULT_HELPER))
        blocco = out.getvalue()
        self.assertIn("sudo useradd", blocco)
        self.assertIn("tsconnect ALL=(root) NOPASSWD: /usr/sbin/ufw status verbose", blocco)
        self.assertIn("tsconnect ALL=(myapp) NOPASSWD: /usr/local/bin/sqlite-snapshot /var/lib/myapp/app.db", blocco)
        # visudo checks the file before it lands in /etc/sudoers.d
        self.assertLess(blocco.index("visudo -cf /tmp/tsconnect.sudoers"), blocco.index("/etc/sudoers.d/tsconnect"))
        self.assertIn("s.backup(d)", blocco)  # the sqlite-snapshot script is included

    def test_add_existing_user_without_sudo(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            ts.cmd_add(ts.parse(["add", "nas", "--user", "admin", "--existing"]))
        blocco = out.getvalue()
        self.assertNotIn("useradd", blocco)
        self.assertNotIn("sudoers", blocco)
        self.assertIn("tee -a", blocco)  # appends the key, does not overwrite authorized_keys
        self.assertEqual(tomllib.loads(ts.HOSTS_FILE.read_text())["hosts"]["nas"]["sudo"], "none")

    def test_sudo_full_and_incompatible_options(self):
        self.assertEqual(ts.sudoers_lines("ops", full=True), ["ops ALL=(ALL) NOPASSWD: ALL"])
        with self.assertRaises(ts.Error):
            ts.cmd_add(ts.parse(["add", "srv", "--sudo-full", "--allow", "/bin/true"]))
        with self.assertRaises(ts.Error):
            ts.cmd_add(ts.parse(["add", "srv", "--sqlite-db", "/x.db"]))  # owner missing
        self.assertNotIn("srv", ts.load_hosts())  # nothing written if validataon fails

    def test_allow_is_validated(self):
        self.assertEqual(ts.parse_allow("/usr/sbin/ufw status"), ("root", "/usr/sbin/ufw status"))
        self.assertEqual(ts.parse_allow("www-data:/usr/bin/id"), ("www-data", "/usr/bin/id"))
        for bad in ("ufw status", "/bin/a, /bin/b", "/bin/a\nroot ALL", "Weird User:/bin/id"):
            with self.assertRaises(ts.Error, msg=bad):
                ts.parse_allow(bad)

    def test_run_separator(self):
        args = ts.parse(["run", "nas", "--sudo", "--", "ls", "-la", "--", "x"])
        self.assertTrue(args.sudo)
        self.assertEqual(args.command, ["ls", "-la", "--", "x"])
        args = ts.parse(["run", "nas", "--timeout", "5", "--", "df -h | head"])
        self.assertEqual((args.sudo, args.timeout, args.command), (False, 5, ["df -h | head"]))


class Live(unittest.TestCase):
    """The wrapper really runs in bash, as the remote shell would."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = Path(self.tmp.name)
        self.log = self.home / ".tsconnect" / "live.log"
        os.environ.pop("TSCONNECT_LIVE", None)

    def tearDown(self):
        self.tmp.cleanup()

    def remote(self, parts, quiet=False, stdin=b"", **kw):
        remote = ts.live_wrap({"live": True}, ts.remote_command(parts), ts.label_for(parts), quiet=quiet)
        return subprocess.run(["sh", "-c", remote], input=stdin, capture_output=True,
                              env={**os.environ, "HOME": str(self.home)}, **kw)

    def test_output_and_exit_code_unchanged_and_copied_to_log(self):
        r = self.remote(["echo out; echo err >&2; exit 3"])
        self.assertEqual((r.returncode, r.stdout, r.stderr), (3, b"out\n", b"err\n"))
        log = self.log.read_text()
        self.assertIn("▶", log)
        self.assertIn("echo out; echo err >&2; exit 3", log)
        self.assertIn("out", log)
        self.assertIn("err", log)
        self.assertIn("✘ exit 3", log)
        self.assertEqual(oct(self.log.parent.stat().st_mode & 0o777), "0o700")

    def test_success(self):
        r = self.remote(["printf", "a b"])
        self.assertEqual((r.returncode, r.stdout), (0, b"a b"))
        self.assertIn("✔ exit 0", self.log.read_text())

    def test_quiet_does_not_log_data_and_passes_it_intact(self):
        data = bytes(range(256)) * 400
        r = self.remote(["cat"], quiet=True, stdin=data)
        self.assertEqual(r.stdout, data)
        log = self.log.read_bytes()
        self.assertNotIn(data[:64], log)
        self.assertIn("✔ exit 0".encode(), log)

    def test_off_when_machine_has_no_live(self):
        self.assertEqual(ts.live_wrap({}, "ls", "ls"), "ls")
        os.environ["TSCONNECT_LIVE"] = "1"
        self.assertNotEqual(ts.live_wrap({}, "ls", "ls"), "ls")

    def test_oversized_log_is_truncated(self):
        self.log.parent.mkdir(parents=True)
        self.log.write_bytes(b"x" * (ts.LIVE_MAX_BYTES + 1))
        self.remote(["true"])
        self.assertLess(self.log.stat().st_size, 1000)

    def test_labels(self):
        self.assertEqual(ts.label_for(["ufw", "status"], sudo=True), "[root] ufw status")
        self.assertEqual(ts.label_for(["id"], sudo_user="myapp"), "[as myapp] id")


if __name__ == "__main__":
    unittest.main()
