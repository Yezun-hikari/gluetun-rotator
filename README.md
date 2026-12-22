# gluetun-rotator

Verbindet das VPN von gluetun neu, wenn `CHECK_URL` mit HTTP 403 antwortet. Python-Standardbibliothek, kein Docker-Socket.

## Einrichten

1. Key erzeugen: `docker run --rm qmcgaw/gluetun genkey`
2. `gluetun/auth/config.toml.example` nach `gluetun/auth/config.toml` kopieren und den Key eintragen. Gibt es schon eine `config.toml`, nur den `[[roles]]`-Block anhängen.
3. `.env.example` nach `.env` kopieren und ausfüllen.
4. Den Dienst `gluetun-rotator` und das Volume aus `compose.example.yml` in **dieselbe** Compose-Datei wie dein gluetun übernehmen.
5. `docker compose up -d`, dann `docker compose logs -f gluetun-rotator`.

## Image und Updates

`ghcr.io/yezun-hikari/gluetun-rotator` (amd64, arm64), gebaut bei jedem GitHub-Release. Aktualisieren: `docker compose pull gluetun-rotator`, dann `docker compose up -d`.

## Variablen

| Name | Standard | Bedeutung |
|---|---|---|
| `CHECK_URL` | (Pflicht) | URL, die geprüft wird |
| `GLUETUN_API_KEY` | (Pflicht) | Key aus `config.toml` |
| `USER_AGENT` | `VLC/3.0.20 LibVLC/3.0.20` | User-Agent der Prüfung |
| `CHECK_INTERVAL` | `300` | Sekunden zwischen Prüfungen |
| `MAX_ROTATIONS` | `5` | Versuche hintereinander |
| `COOLDOWN` | `1800` | Pause in Sekunden danach |

Nur 403 rotiert. Timeouts, DNS-Fehler, 5xx und andere 4xx werden nur geloggt. `CHECK_URL` und Key erscheinen nie im Log.

## Wählt stop/start einen neuen Server?

Meistens, aber nicht garantiert (Stand: Quellcode `master`):

- Jeder Start baut die Verbindung neu auf. Im Auswahlmodus `random` wird die Serverliste dabei neu gemischt ([connection.go](https://github.com/qdm12/gluetun/blob/master/internal/provider/utils/connection.go), [pick.go](https://github.com/qdm12/gluetun/blob/master/internal/provider/utils/pick.go)). Zufällig kann derselbe Server wiederkommen.
- Immer derselbe Server: Filter (`SERVER_HOSTNAMES`, Stadt usw.) lassen nur eine IP übrig, `*_ENDPOINT_IP` ist gesetzt, oder du nutzt einen Custom-Provider mit fester Endpoint-IP.
- Ein neuer Server kann trotzdem eine gesperrte IP haben. Je weiter die Filter, desto besser.

Das Log zeigt nach jeder Rotation `alte IP -> neue IP`. Steht dort oft `(unverändert!)`, sind die Filter zu eng. `PUBLICIP_ENABLED` darf in gluetun nicht abgeschaltet sein.

## Was passiert, wenn gluetun neu startet?

Der Rotator teilt sich das Netzwerk von gluetun. Startet gluetun neu, hängt er im alten, toten Netzwerk.

| Fall | Ergebnis |
|---|---|
| `docker compose restart gluetun` oder `up -d` mit Änderung an gluetun | Compose startet den Rotator mit neu (`restart: true`) |
| Absturz oder `docker restart gluetun` | `restart: true` greift [nicht](https://docs.docker.com/reference/compose-file/workload-spec/#depends_on). Der Rotator beendet sich, wenn der Control-Server 3-mal nicht erreichbar ist (bis etwa 90 s), und `restart: unless-stopped` startet ihn neu |
| gluetun außerhalb dieser Compose-Datei neu erstellt (z. B. durch Watchtower) | Neue Container-ID, ein Neustart reicht nicht: `docker compose up -d` |

Das gilt auch für deine anderen Dienste hinter gluetun: sie brauchen ebenfalls `depends_on` mit `restart: true` und haben die Selbstbeendigung nicht.

Jede Rotation trennt kurz **alle** Verbindungen aller Dienste hinter gluetun, auch laufende Streams.

## Test

`python -m unittest -v`
