---
name: tsconnect
description: Raggiunge da questa macchina le altre macchine della tailnet Tailscale dell'utente (Raspberry, NAS, PC, altri server) via SSH con la CLI tsconnect (<DIR>/tsconnect) - verifica che una macchina sia raggiungibile, ne legge stato e configurazione, esegue comandi, copia file o una copia coerente di un database SQLite per analizzarla qui, controlla il certificato di un servizio, registra nuove macchine. Usala quando l'utente dice "collegati al raspberry/al pi/al nas/a <macchina>", "vai su <macchina> e controlla...", "prendi il db da <macchina>", "verifica la configurazione di <macchina>", "aggiungi una macchina a tsconnect", o dice /tsconnect.
---

# Tailscale Connect

Un solo eseguibile, **sempre con path assoluto** (la skill gira da qualunque cwd;
`<DIR>` è la cartella di installazione, vedi README § Installazione):

```bash
<DIR>/tsconnect <comando>
```

Le macchine conosciute sono in `<DIR>/hosts.toml`
(alias → nome nella tailnet, utente SSH, scopo, porte, note). Ogni accesso remoto è
annotato in `<DIR>/state/log.jsonl`. Dettagli e installazione:
`<DIR>/README.md`.

| Comando | Cosa fa |
|---|---|
| `doctor` | controlla la configurazione locale (Tailscale, tag, shields-up, chiave, registro) |
| `status` | macchine visibili nella tailnet, online, scadenza della chiave Tailscale |
| `hosts` | macchine registrate, con stato e scopo |
| `check HOST` | ping Tailscale, porta SSH, login, sistema, utente, sudo senza password |
| `run HOST [--sudo \| --sudo-user U] [--timeout S] -- COMANDO` | esegue un comando |
| `pull HOST PERCORSO DEST [--sudo...]` | copia un file o una cartella (tar via SSH) nella cartella DEST |
| `sqlite HOST DB DEST [--sudo...]` | copia coerente di un DB SQLite (API di backup), con controllo integrità |
| `tls HOST PORTA` | certificato servito sulla porta, e quali nomi Tailscale copre |
| `install-watch HOST` | installa `tsconnect-watch` sulla macchina (modalità live, serve sudo completo) |
| `key` | crea/mostra la chiave SSH dedicata e la riga per `authorized_keys` |
| `add ALIAS [--user U --existing] [--tailscale NOME] [--purpose ...] [--ports 8000] [--allow CMD] [--sqlite-db DB --sqlite-owner U] [--sudo-full]` | registra una macchina e stampa il blocco da incollare lì |
| `helper` | stampa lo script `sqlite-snapshot` |
| `watch-script` | stampa lo script `tsconnect-watch`, per installarlo a mano |
| `acl` | regole ACL da incollare nella policy Tailscale, generate da hosts.toml |

## 1. Prima di tutto

1. `tsconnect doctor`. Se Tailscale manca o non è connesso su questa macchina, **non
   installarlo né lanciare `tailscale up` senza chiedere**: proponi i passi del README
   (§ Installazione) e aspetta il sì dell'utente. Il login lo fa l'utente aprendo il link.
2. `tsconnect hosts`. Se la macchina richiesta non c'è, vedi § 4.
3. `tsconnect check HOST` prima del primo `run` della sessione: dice subito se il problema
   è la tailnet, l'ACL, il firewall remoto o la chiave.

## 2. Regola d'oro: solo lettura senza chiedere

Senza conferma puoi: `status`, `hosts`, `check`, `tls`, `pull`, `sqlite`, e `run` con
comandi **che leggono** (`cat`, `ls`, `systemctl status`, `journalctl`, `ufw status`,
`df`, `ss -tlnp`, `sqlite3 -readonly`...), anche con `--sudo` quando servono permessi.

Prima di qualunque comando che **modifica** la macchina remota (installare/aggiornare
pacchetti, scrivere o cancellare file, `systemctl restart/enable`, cambiare firewall,
utenti, crontab, configurazioni, `tailscale set/up`, riavviare) **fermati e chiedi**,
indicando il comando esatto e la macchina. Il sì vale per quel comando, non per i successivi.
Nel dubbio se un comando scrive, consideralo una modifica.

## 3. Dati copiati dalle macchine

- Metti le copie (`pull`, `sqlite`) nella **cartella scratchpad della sessione**, mai
  dentro un repo o in `/tmp`. Alla fine dell'analisi cancellale e dillo all'utente.
- Sono spesso dati personali (spese, documenti, log): non inviarli a servizi esterni,
  non pubblicarli in artifact senza che l'utente lo chieda.
- Per i DB SQLite usa sempre `sqlite`, mai `pull` del file `.db`: con il database in uso
  (WAL) la copia del file può risultare incoerente. Poi apri la copia in sola lettura
  (`sqlite3 -readonly` o `file:...?mode=ro` in Python).
- Se serve un utente specifico per leggere il DB (es. il servizio che lo possiede):
  `--sudo-user UTENTE`; richiede sudo senza password sulla macchina (lo dice `check`).

## 4. Aggiungere una macchina

1. `tsconnect status` per vedere il nome esatto nella tailnet.
2. Chiedi all'utente lo scopo della macchina e **il livello di sudo** (vedi README §
   Aggiungere una macchina): nessuno (default), limitato a comandi precisi
   (`--allow`, `--sqlite-db/--sqlite-owner`) o completo (`--sudo-full`). Consiglia il
   minimo che serve per lo scopo dichiarato e spiega il rischio del completo: chi
   entrasse in questa macchina avrebbe anche quella.
3. `tsconnect add ALIAS ...` stampa un blocco da incollare **sulla macchina remota** da
   un utente con sudo: lo esegue l'utente, tu non hai ancora accesso. Consiglia di
   incollarlo intero (righe spezzate = passi saltati). Le regole sudo sono verificate
   con `visudo -cf` prima di essere installate.
4. Se la tailnet usa il tag: `tsconnect acl` stampa la policy aggiornata da applicare
   nella console (https://login.tailscale.com/admin/acls). Lo fa l'utente.
5. `tsconnect check ALIAS`: mostra anche cosa l'utente può fare con sudo.

Se un compito richiede un permesso che l'utente remoto non ha (`sudo: a password is
required`, `Permission denied`): **non cercare strade alternative**. Dì quale comando
servirebbe e proponi all'utente come allargare i permessi (regola in
`/etc/sudoers.d/` sulla macchina, poi `sudo` in `hosts.toml`), oppure di eseguirlo lui.

## 5. Modalità live

Se la macchina ha `live = true` in `hosts.toml`, tutto ciò che esegui compare in
tempo reale sul suo schermo, se l'utente ha `tsconnect-watch` aperto. Conseguenze:
- l'utente può star guardando, o registrando una demo: comandi leggibili, uno scopo per
  comando, niente righe chilometriche quando se ne possono fare due chiare;
- non mostrare segreti a schermo (vale sempre, qui ancora di più): niente `cat` di `.env`
  o chiavi, filtra l'output alla fonte;
- `sqlite` e `pull` compaiono solo come riga riassuntiva, senza i dati.

Installare `tsconnect-watch` (`install-watch`) è una modifica alla macchina: chiedi prima.

## 6. Errori comuni

- `porta 22: NON raggiungibile` → ACL Tailscale senza la porta per il tag di questa
  macchina (`tsconnect acl`), oppure firewall remoto (es. ufw che apre 22 solo su
  `tailscale0`: va bene, ma deve aprirla).
- `Permission denied (publickey)` → chiave non in `authorized_keys` dell'utente remoto.
- `sudo: a password is required` → il comando non è tra quelli consentiti all'utente
  remoto (`check` li elenca): vedi § 4, ultimo paragrafo.
- `REMOTE HOST IDENTIFICATION HAS CHANGED` → **non** cancellare la riga da
  `state/known_hosts` da solo: riferiscilo all'utente (macchina reinstallata o problema).
- La chiave Tailscale di una macchina in `status` risulta in scadenza o scaduta → avvisa
  l'utente: va disattivata la key expiry nella console, altrimenti la macchina sparisce.

Non stampare segreti trovati sulle macchine (file `.env`, chiavi, token): se un comando
li mostrerebbe, filtra o descrivi solo che ci sono.
