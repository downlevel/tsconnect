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


class Risoluzione(unittest.TestCase):
    def test_trova_per_nome_magicdns_hostname_e_ip(self):
        for nome in ("homeserver", "HomeServer", "raspberrypi", "homeserver.tail1234.ts.net", "100.100.1.2"):
            self.assertEqual(ts.find_peer(STATUS, nome)["HostName"], "raspberrypi", nome)

    def test_nome_sconosciuto(self):
        self.assertIsNone(ts.find_peer(STATUS, "nas"))

    def test_preferisce_ipv4(self):
        self.assertEqual(ts.ip_of(STATUS["Peer"]["k1"]), "100.100.1.2")


class Scadenza(unittest.TestCase):
    now = dt.datetime(2027, 4, 1, tzinfo=dt.timezone.utc)

    def test_disattivata(self):
        self.assertEqual(ts.key_expiry(STATUS["Peer"]["k2"], self.now), "disattivata")

    def test_futura(self):
        self.assertEqual(ts.key_expiry(STATUS["Peer"]["k1"], self.now), "2027-05-01 (tra 30 giorni)")

    def test_scaduta(self):
        later = dt.datetime(2027, 6, 1, tzinfo=dt.timezone.utc)
        self.assertTrue(ts.key_expiry(STATUS["Peer"]["k1"], later).startswith("SCADUTA"))


class ComandoRemoto(unittest.TestCase):
    def test_stringa_singola_passa_intatta(self):
        self.assertEqual(ts.remote_command(["ls -la | head"]), "ls -la | head")

    def test_argomenti_quotati(self):
        self.assertEqual(ts.remote_command(["ls", "a b"]), "ls 'a b'")

    def test_sudo_utente_con_riga_di_shell(self):
        self.assertEqual(ts.remote_command(["df -h | head"], sudo_user="myapp"),
                         "sudo -n -u myapp sh -c 'df -h | head'")

    def test_sudo_con_argomenti_esegue_direttamente(self):
        # deve coincidere con una regola sudoers come '/usr/sbin/ufw status verbose'
        self.assertEqual(ts.remote_command(["ufw", "status", "verbose"], sudo=True), "sudo -n ufw status verbose")
        self.assertEqual(ts.remote_command(["/usr/local/bin/sqlite-snapshot", "/var/lib/x.db"], sudo_user="myapp"),
                         "sudo -n -u myapp /usr/local/bin/sqlite-snapshot /var/lib/x.db")


class AddEAcl(unittest.TestCase):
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

    def test_add_scrive_toml_valido_e_acl_usa_ip_e_porte(self):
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

    def test_add_rifiuta_duplicati_e_alias_strani(self):
        ts.cmd_add(ts.parser().parse_args(["add", "nas", "--user", "admin"]))
        with self.assertRaises(ts.Errore):
            ts.cmd_add(ts.parser().parse_args(["add", "nas", "--user", "admin"]))
        with self.assertRaises(ts.Errore):
            ts.cmd_add(ts.parser().parse_args(["add", "Nas Casa", "--user", "admin"]))

    def test_add_utente_dedicato_con_sqlite_e_comandi(self):
        argv = ["add", "homeserver", "--purpose", "archivio", "--ports", "8443",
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
        # visudo controlla il file prima che finisca in /etc/sudoers.d
        self.assertLess(blocco.index("visudo -cf /tmp/tsconnect.sudoers"), blocco.index("/etc/sudoers.d/tsconnect"))
        self.assertIn("s.backup(d)", blocco)  # lo script sqlite-snapshot è incluso

    def test_add_utente_esistente_senza_sudo(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            ts.cmd_add(ts.parse(["add", "nas", "--user", "admin", "--existing"]))
        blocco = out.getvalue()
        self.assertNotIn("useradd", blocco)
        self.assertNotIn("sudoers", blocco)
        self.assertIn("tee -a", blocco)  # aggiunge la chiave, non sovrascrive authorized_keys
        self.assertEqual(tomllib.loads(ts.HOSTS_FILE.read_text())["hosts"]["nas"]["sudo"], "none")

    def test_sudo_full_e_opzioni_incompatibili(self):
        self.assertEqual(ts.sudoers_lines("ops", full=True), ["ops ALL=(ALL) NOPASSWD: ALL"])
        with self.assertRaises(ts.Errore):
            ts.cmd_add(ts.parse(["add", "srv", "--sudo-full", "--allow", "/bin/true"]))
        with self.assertRaises(ts.Errore):
            ts.cmd_add(ts.parse(["add", "srv", "--sqlite-db", "/x.db"]))  # manca l'owner
        self.assertNotIn("srv", ts.load_hosts())  # nessuna scrittura se la validazione fallisce

    def test_allow_validato(self):
        self.assertEqual(ts.parse_allow("/usr/sbin/ufw status"), ("root", "/usr/sbin/ufw status"))
        self.assertEqual(ts.parse_allow("www-data:/usr/bin/id"), ("www-data", "/usr/bin/id"))
        for cattivo in ("ufw status", "/bin/a, /bin/b", "/bin/a\nroot ALL", "Utente Strano:/bin/id"):
            with self.assertRaises(ts.Errore, msg=cattivo):
                ts.parse_allow(cattivo)

    def test_run_separatore(self):
        args = ts.parse(["run", "nas", "--sudo", "--", "ls", "-la", "--", "x"])
        self.assertTrue(args.sudo)
        self.assertEqual(args.command, ["ls", "-la", "--", "x"])
        args = ts.parse(["run", "nas", "--timeout", "5", "--", "df -h | head"])
        self.assertEqual((args.sudo, args.timeout, args.command), (False, 5, ["df -h | head"]))


class Live(unittest.TestCase):
    """L'involucro gira davvero in bash, come farebbe la shell remota."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = Path(self.tmp.name)
        self.log = self.home / ".tsconnect" / "live.log"
        os.environ.pop("TSCONNECT_LIVE", None)

    def tearDown(self):
        self.tmp.cleanup()

    def remoto(self, parts, quiet=False, stdin=b"", **kw):
        remote = ts.live_wrap({"live": True}, ts.remote_command(parts), ts.label_for(parts), quiet=quiet)
        return subprocess.run(["sh", "-c", remote], input=stdin, capture_output=True,
                              env={**os.environ, "HOME": str(self.home)}, **kw)

    def test_output_ed_esito_invariati_e_copiati_nel_log(self):
        r = self.remoto(["echo fuori; echo errore >&2; exit 3"])
        self.assertEqual((r.returncode, r.stdout, r.stderr), (3, b"fuori\n", b"errore\n"))
        log = self.log.read_text()
        self.assertIn("▶", log)
        self.assertIn("echo fuori; echo errore >&2; exit 3", log)
        self.assertIn("fuori", log)
        self.assertIn("errore", log)
        self.assertIn("✘ exit 3", log)
        self.assertEqual(oct(self.log.parent.stat().st_mode & 0o777), "0o700")

    def test_successo(self):
        r = self.remoto(["printf", "a b"])
        self.assertEqual((r.returncode, r.stdout), (0, b"a b"))
        self.assertIn("✔ exit 0", self.log.read_text())

    def test_quiet_non_scrive_i_dati_e_li_passa_intatti(self):
        dati = bytes(range(256)) * 400
        r = self.remoto(["cat"], quiet=True, stdin=dati)
        self.assertEqual(r.stdout, dati)
        log = self.log.read_bytes()
        self.assertNotIn(dati[:64], log)
        self.assertIn("✔ exit 0".encode(), log)

    def test_spento_se_la_macchina_non_ha_live(self):
        self.assertEqual(ts.live_wrap({}, "ls", "ls"), "ls")
        os.environ["TSCONNECT_LIVE"] = "1"
        self.assertNotEqual(ts.live_wrap({}, "ls", "ls"), "ls")

    def test_log_troppo_grande_viene_svuotato(self):
        self.log.parent.mkdir(parents=True)
        self.log.write_bytes(b"x" * (ts.LIVE_MAX_BYTES + 1))
        self.remoto(["true"])
        self.assertLess(self.log.stat().st_size, 1000)

    def test_etichette(self):
        self.assertEqual(ts.label_for(["ufw", "status"], sudo=True), "[root] ufw status")
        self.assertEqual(ts.label_for(["id"], sudo_user="myapp"), "[as myapp] id")


if __name__ == "__main__":
    unittest.main()
