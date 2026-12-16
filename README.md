# tsconnect

Permette a una macchina, per esempio questa VPS, di raggiungere le altre macchine della
propria rete Tailscale (Raspberry, NAS, PC, altri server). Si collega via SSH per
controllarle, leggerne la configurazione e copiarne dati, compresa una copia coerente
di un database SQLite da analizzare qui. Di solito è un agente (Claude Code) a usarlo
attraverso la skill `tsconnect`, ma funziona anche a mano.

Usa solo la libreria standard di Python 3.11 o successivo e i comandi `tailscale`,
`ssh`, `tar` e `openssl`. Non serve un virtualenv.

## Com'è fatto e perché

- **SSH classico con una chiave dedicata** (`~/.ssh/tailscale_connect_ed25519`), che
  passa dentro la rete Tailscale. Funziona su qualunque macchina con sshd, non dipende
  dalle regole "ssh" di Tailscale (in modalità `check` chiederebbero il login nel
  browser e bloccherebbero l'automazione) e si revoca senza toccare altre chiavi.
- **La chiave vale solo dalla rete Tailscale.** Nella riga di `authorized_keys` c'è
  `from="100.64.0.0/10,fd7a:115c:a1e0::/48"`: chi la rubasse non potrebbe usarla da
  Internet.
- **La macchina che si collega entra con un tag ACL** (`tag:vps`). La policy le apre
  solo le porte elencate in `hosts.toml`. Una macchina esposta su Internet, come una
  VPS, non deve vedere tutta la rete di casa.
- **`--shields-up`**: nessuna macchina della rete Tailscale può aprire connessioni verso
  la macchina che si collega. Non serve, perché le connessioni partono solo da lei.
- **`--accept-dns=false`**: Tailscale non tocca il DNS di sistema. I nomi delle
  macchine li risolve `tsconnect` leggendo `tailscale status --json`.
- **Comandi mai interattivi** (`BatchMode`, timeout, stdin chiuso): un agente non può
  rispondere a una richiesta di password, quindi deve ricevere un errore chiaro invece
  di restare bloccato.
- **Registro di ogni accesso** in `state/log.jsonl`: quale macchina, quale comando, quando.
- **Chiave dell'host salvata al primo collegamento** (`accept-new`) in un
  `state/known_hosts` separato. Se poi la chiave cambia, il collegamento viene rifiutato.

## Installazione su una nuova macchina che si collega

Scegli una cartella di installazione, per esempio `/opt/tsconnect`:

```bash
DIR=/opt/tsconnect
git clone <questo repo> "$DIR"   # oppure copia la cartella
cp "$DIR/hosts.example.toml" "$DIR/hosts.toml"   # poi modificalo
"$DIR/tsconnect" key

# la skill per Claude Code, con il percorso di installazione al posto di <DIR>
mkdir -p ~/.claude/skills/tsconnect
sed "s#<DIR>#$DIR#g" "$DIR/skill/SKILL.md" > ~/.claude/skills/tsconnect/SKILL.md
```

Dopo un `git pull` che cambia `skill/SKILL.md`, ripeti l'ultimo comando.

### Tailscale su Debian o Ubuntu

```bash
. /etc/os-release
curl -fsSL https://pkgs.tailscale.com/stable/$ID/$VERSION_CODENAME.noarmor.gpg \
  | sudo tee /usr/share/keyrings/tailscale-archive-keyring.gpg >/dev/null
curl -fsSL https://pkgs.tailscale.com/stable/$ID/$VERSION_CODENAME.tailscale-keyring.list \
  | sudo tee /etc/apt/sources.list.d/tailscale.list
sudo apt-get update && sudo apt-get install -y tailscale
```

### Policy (ACL) nella console Tailscale, prima del login

`tailscale up --advertise-tags=tag:vps` funziona solo se il tag esiste già nella
policy. In https://login.tailscale.com/admin/acls aggiungi le regole che stampa
`tsconnect acl`, cioè `tagOwners`, `hosts` e le `grants` (sintassi attuale della policy).
Le grants vanno a **sostituire** quella predefinita `src: *` → `dst: *`, che darebbe
alla VPS accesso a tutto.

### Login

```bash
sudo tailscale up --hostname=<nome> --advertise-tags=tag:vps --shields-up --accept-dns=false
```

Il comando stampa un link: va aperto e approvato dal proprietario della rete
Tailscale. Un dispositivo con tag non ha scadenza della chiave.

Controlla tutto con `tsconnect doctor`.

## Aggiungere una macchina da raggiungere

Ogni macchina si aggiunge con lo stesso schema. Cambia solo quello che l'utente può
fare con sudo, e quello va deciso caso per caso.

**Sempre uguale**
1. Tailscale installato sulla macchina e collegato alla stessa tailnet.
2. Un utente dedicato (`tsconnect`) senza password, nei gruppi `adm` e
   `systemd-journal` per leggere i log, con la chiave della VPS accettata solo da
   indirizzi Tailscale. In alternativa un utente che esiste già (`--existing`).
3. Una grant nella policy Tailscale per le porte della macchina (`tsconnect acl`).
4. Una voce in `hosts.toml`, scritta da `tsconnect add`.

**Da scegliere caso per caso: sudo**

| Livello | Opzioni di `add` | Cosa si può fare da qui |
|---|---|---|
| nessuno (default) | — | leggere ciò che un utente normale legge: spazio disco, processi, servizi, log, file non riservati; lanciare script nella propria home |
| limitato | `--allow '[UTENTE:]/percorso/comando args'` (ripetibile), `--sqlite-db PERCORSO --sqlite-owner UTENTE` | in più, **solo** i comandi elencati, con gli argomenti esatti |
| completo | `--sudo-full` | tutto: installare, riavviare, modificare configurazioni |

Il limite lo impone la macchina remota, non l'agente. La regola "prima si legge, per
le modifiche si chiede" della skill vale a ogni livello. Con sudo completo però resta
una regola di comportamento: chi entrasse nella VPS avrebbe la macchina in mano.

```bash
tsconnect status                                     # nome esatto nella tailnet
tsconnect add nas --purpose "NAS di casa" --ports 5000 \
    --allow "/usr/sbin/ufw status verbose"
# incolla sulla macchina remota il blocco stampato, da un utente che ha già sudo
tsconnect acl                                        # policy aggiornata con le nuove porte
tsconnect check nas                                  # mostra anche cosa può fare con sudo
```

Il blocco stampato crea l'utente, autorizza la chiave, installa `sqlite-snapshot` se
serve e scrive le regole sudo in `/etc/sudoers.d/`. Le regole vengono controllate con
`visudo -cf` **prima** di essere installate: un file sudoers sbagliato può bloccare
sudo per tutti.

Per allargare i permessi di una macchina già registrata si modifica il file in
`/etc/sudoers.d/` sulla macchina, poi `sudo` in `hosts.toml`.

Sulla macchina remota serve sshd raggiungibile da `tailscale0`, e `python3` per
`sqlite`. Senza sudo senza password per il comando richiesto, `tsconnect` si ferma con
un errore invece di chiedere la password.

### Esempio: un Raspberry con un'app web e il suo database

```bash
tsconnect add homeserver --purpose "Server di casa" --ports 8443 \
    --allow "/usr/sbin/ufw status" --allow "/usr/sbin/ufw status verbose" \
    --sqlite-db /var/lib/myapp/app.db --sqlite-owner myapp
```

La porta 8443 serve per `tsconnect tls homeserver 8443`. Il database si copia con
`tsconnect sqlite homeserver /var/lib/myapp/app.db DEST --sudo-user myapp`.

## Modalità live: vedere sulla macchina cosa succede

Con `live = true` nella voce di una macchina in `hosts.toml`, ogni comando lanciato da
qui viene mostrato **sulla macchina remota**, in tempo reale: intestazione con l'orario,
output, ed esito in verde o in rosso con la durata. Utile per controllare cosa fa
l'agente, o per una demo con le due console affiancate.

```bash
tsconnect install-watch homeserver    # installa /usr/local/bin/tsconnect-watch (serve sudo completo)
# oppure, a mano sulla macchina: tsconnect watch-script > tsconnect-watch, poi installalo
```

Sulla macchina remota:

```bash
tsconnect-watch        # da ora in poi
tsconnect-watch -a     # anche lo storico
```

Come funziona: ogni comando remoto passa da un piccolo involucro bash che ne copia
l'output in `~/.tsconnect/live.log` dell'utente `tsconnect`. Per chi chiama non cambia
nulla: stdout e stderr restano separati e il codice di uscita è quello del comando.
- Le copie binarie (`sqlite`, `pull`) compaiono solo come riga riassuntiva: i dati non
  passano dal log né dallo schermo.
- Il log è leggibile solo da `tsconnect` e da root (`tsconnect-watch` usa sudo se serve).
  Si svuota da solo oltre i 5 MB.
- Ogni comando lascia anche una riga nel journal: `journalctl -t tsconnect`.
- Si spegne per una macchina togliendo `live = true`, o per un solo comando con
  `TSCONNECT_LIVE=0`.

**Prima di registrare una demo:** a schermo compaiono nomi e IP della tailnet, utenti,
percorsi e l'output dei comandi. Prepara comandi scelti apposta.

## Comandi

Vedi `tsconnect --help` e la tabella in `skill/SKILL.md`. Il comando remoto di `run`
va sempre dopo `--`:

```bash
tsconnect run homeserver -- systemctl status myapp --no-pager
tsconnect run homeserver --sudo -- ufw status verbose
tsconnect sqlite homeserver /var/lib/myapp/app.db ./app.db --sudo-user myapp
tsconnect tls homeserver 8443
```

## Test

```bash
python3 -m unittest discover -s tests
```

## Licenza

MIT, vedi `LICENSE`.
