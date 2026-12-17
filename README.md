<img src="assets/icons/caffeine-on.svg" width="48" height="48" alt="Caffeine">

# Caffeine

Una tazzina nel tray di **KDE Plasma 6** per mantenere sveglio il laptop quando serve, anche con il coperchio chiuso. Si controlla con un clic o dal terminale e ripristina le impostazioni precedenti quando viene disattivata.

**Di default la protezione è spenta e la modalità automatica è disabilitata.** Il servizio parte all'accesso per mostrare il tray: servizio in esecuzione non significa protezione attiva.

## Installazione

Servono KDE Plasma 6, `systemd-logind` e:

- Python di sistema (`/usr/bin/python3`) con PyGObject;
- `librsvg` e GdkPixbuf con GObject introspection per le icone;
- `kreadconfig6` e `kwriteconfig6` di KDE Frameworks 6.

Su Arch Linux i pacchetti Python/rendering sono `python-gobject`, `librsvg` e `gdk-pixbuf2`.

Da un terminale della propria sessione KDE, senza `sudo`:

```bash
git clone https://github.com/alepasx/caffeine.git
cd caffeine
./scripts/install.sh
```

L'installer abilita e avvia `caffeine.service` per l'utente e installa:

| Componente | Percorso |
| --- | --- |
| Comando | `~/.local/bin/caffeine` |
| Icone | `~/.local/share/icons/hicolor/scalable/status/` |
| Voce del menu applicazioni | `~/.local/share/applications/caffeine-toggle.desktop` |
| Servizio | `~/.config/systemd/user/caffeine.service` |

**Conserva la cartella clonata:** il comando installato carica il codice da quella posizione. Se la sposti, esegui nuovamente l'installer. Assicurati che `~/.local/bin` sia nel `PATH`, oppure usa `~/.local/bin/caffeine`.

## Uso dal tray

- **Clic sinistro:** attiva/disattiva la protezione manuale.
- **Tasto destro:** stato, timer da 30 minuti / 1 / 2 / 4 ore, attivazione senza scadenza, modalità automatica, notifiche e uscita.

Le icone sono sottili, senza riempimento e con colori tenui:

| Icona | Stato |
| --- | --- |
| <img src="assets/icons/caffeine-off.svg" width="28" alt="Spento"> Grigia barrata | Protezione inattiva; può anche indicare automatico abilitato ma in attesa |
| <img src="assets/icons/caffeine-on.svg" width="28" alt="Manuale"> Ambra con vapore | Protezione manuale, con o senza timer |
| <img src="assets/icons/caffeine-auto.svg" width="28" alt="Automatico"> Azzurro-grigia con piccola A | Protezione attivata automaticamente |

Il tooltip e `caffeine status` distinguono l'automatico in attesa dalla modalità completamente spenta.

## Comandi

```bash
caffeine on                  # Attiva senza scadenza
caffeine on --minutes 60     # Attiva per un'ora
caffeine on --hours 2        # Attiva per due ore
caffeine off                 # Toglie l'attivazione manuale
caffeine toggle              # Commuta l'attivazione manuale
caffeine status              # Stato, attività rilevate e protezioni
caffeine status --json       # Stato in JSON
caffeine check               # Diagnostica di sistema e KDE
```

Per spegnere completamente la protezione, anche se l'automatico era abilitato:

```bash
caffeine auto off
caffeine off
```

L'attivazione manuale ha precedenza su quella automatica. Perciò `caffeine off`, da solo, può lasciare la protezione attiva se l'automatico rileva ancora un'attività. Analogamente, disabilitare solo l'automatico non spegne una sessione manuale.

## Automatico: funzionamento e limiti

È facoltativo e disabilitato di default:

```bash
caffeine auto on
caffeine auto off
```

Quando abilitato, controlla **ogni 5 secondi**:

- gli inibitori di `systemd-logind` per riconoscere gli agenti T3 Code al lavoro;
- i processi dell'utente per riconoscere `claude`, `claude-code`, `codex`, `opencode`, `aider`, `llama-server`, `llama-cli`, `ollama run` / `runner` e `lms chat` / `load`;
- eventuali corrispondenze personalizzate in `watch_processes`.

Esempio: un agente T3 Code inizia a lavorare; al controllo successivo Caffeine si attiva. Quando nessuna sorgente viene più rilevata, attende 60 secondi prima di rilasciare la protezione.

**Il rilevamento dei processi non distingue una generazione AI da un programma aperto in attesa.** Una sessione Codex o un server LLM ancora aperto può mantenere la protezione attiva. Non rileva genericamente ChatGPT o altri servizi AI aperti nel browser. Non è implementata un'integrazione a eventi per l'inizio/fine di ogni risposta AI.

Con automatico disabilitato e senza timer manuale, **non viene eseguito il controllo periodico ogni 5 secondi**. Il timer periodico serve solo all'automatico o a una sessione manuale con scadenza; quest'ultima non esegue scansioni delle attività se l'automatico è spento.

Per legare la protezione alla durata di un comando senza scansioni, partendo con l'automatico spento:

```bash
caffeine on
codex
caffeine off
```

In questo esempio la protezione copre tutta la sessione Codex, comprese le attese. Il comando finale va eseguito anche se si interrompe la sessione.

## Cosa protegge e come

Quando attivo, Caffeine impedisce la sospensione automatica e il blocco automatico dello schermo, e disabilita l'azione di sospensione alla chiusura del coperchio nei profili alimentatore, batteria e batteria scarica.

Usa quattro meccanismi:

1. Inibitore `systemd-logind` in modalità `block` per `sleep:idle:handle-lid-switch`.
2. Inibizione KDE PowerDevil delle politiche di interruzione sessione e modifica dello schermo (`AddInhibition`, flag `5`).
3. Inibizione di `org.freedesktop.ScreenSaver` / KScreenLocker.
4. Modifiche temporanee a `powerdevilrc` (`LidAction=0`, `AutoSuspendAction=0`) e `kscreenlockerrc` (`Autolock=false`, `LockOnResume=false`).

Prima delle modifiche salva i valori originali in `~/.local/state/caffeine/config_backup.json`. Alla disattivazione o all'uscita normale ripristina i valori e rimuove il backup. Dopo un arresto improvviso il recupero avviene al successivo avvio: il ripristino non può avvenire mentre il servizio non è in esecuzione.

La protezione riguarda le politiche software supportate da KDE/logind: non è una garanzia contro spegnimenti forzati, batteria esaurita o protezioni termiche del firmware. Non sblocca una sessione già bloccata. Con il coperchio chiuso il display interno può spegnersi anche se il computer continua a lavorare.

## Preferenze e riavvio

Le preferenze sono in `~/.config/caffeine/config.json`:

```json
{
  "auto_grace_seconds": 60,
  "auto_mode": false,
  "notifications": true,
  "watch_processes": []
}
```

`watch_processes` contiene sottostringhe da cercare nelle righe di comando dei processi dell'utente. Salva eventuali modifiche manuali mentre il servizio è fermo, poi riavvialo.

L'automatico e le notifiche sono persistenti. **L'attivazione manuale e il suo timer non vengono mantenuti al riavvio del servizio.** Se l'automatico è abilitato, dopo il riavvio può riattivare la protezione quando rileva attività.

## Aggiornamento

Nella cartella clonata:

```bash
git pull --ff-only
./scripts/install.sh
```

L'installer riavvia il servizio. Controlla lo stato e riattiva manualmente la protezione se ti serve.

## Se l'icona non compare

```bash
systemctl --user status caffeine.service
caffeine status
journalctl --user -u caffeine.service -n 50 --no-pager
```

Nelle impostazioni del vassoio di sistema KDE, cerca **Caffeine** e scegli di mostrarlo sempre. Il tray fornisce direttamente immagini ARGB in più dimensioni per evitare problemi di ricerca delle icone nel tema. Un tooltip visibile con immagine mancante indica un problema grafico del tray, non necessariamente una protezione inattiva: verifica `caffeine status` e `caffeine check`.

## Disinstallazione

Dalla cartella clonata, senza `sudo`:

```bash
./scripts/uninstall.sh
```

Lo script ferma e disabilita il servizio, ripristina le impostazioni temporanee durante l'uscita del daemon e rimuove comando, launcher e icone installati. La cartella clonata e le preferenze vengono conservate.

Dopo la disinstallazione, per eliminare anche preferenze e stato, verifica prima che non resti un `config_backup.json` da recuperare, poi:

```bash
rm -rf ~/.config/caffeine ~/.local/state/caffeine
```

## Sviluppo e verifica

```bash
LC_ALL=C.UTF-8 /usr/bin/python3 -m unittest discover -s tests -v
```

I test verificano ripristino delle impostazioni KDE, rilevamento delle attività, precedenza manuale/automatica, scadenze, assenza del timer periodico nell'uso manuale senza scadenza e immagini esportate al tray. I test unitari non sostituiscono una prova fisica del coperchio sul proprio hardware.
