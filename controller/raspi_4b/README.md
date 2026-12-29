# HomeNodes controller for Raspberry Pi 4B

The first controller version discovers HomeNodes HTTPS services advertised
over mDNS, displays their status response, and stores their public server
certificates. Routine polling calls only `GET /api/v1/status`. User-initiated
writes are limited to actuator modes, default run-on durations, and schedule
rules exposed by the client status API.

API polling is locked after every container start. An operator must unlock the
controller through the HTTPS dashboard before polling starts. API credentials
and the latest raw status responses are encrypted in a local state file. The
master passphrase and derived encryption key are not persisted by the app.

## How client hostnames are found

Each HomeNodes ESP32 sets its Wi-Fi hostname and starts mDNS using its
`CLIENT_ID`. For example, a client configured as
`homenodes-ir-relay-env-01` announces the hostname
`homenodes-ir-relay-env-01.local`. The firmware also advertises
`_https._tcp.local` on port 443. This controller listens for those service
announcements and displays their hostname, HTTPS port, and IPv4 addresses.

This finds services on the same multicast-capable local network, not every
device on the LAN. A device that does not advertise HTTPS through mDNS will not
appear. An mDNS announcement is not itself authentication: before making a
status request, the controller verifies both the uploaded certificate and the
TLS hostname `<CLIENT_ID>.local`.

## Configure and start

The app container and Caddy use host networking so mDNS multicast works. The
app listens on `127.0.0.1:8000`; Caddy serves the dashboard on ports 80 and 443.
Create the Pi dashboard certificate and local CA:

```sh
./create-certificates.sh junge
docker compose up --build -d
docker compose logs --tail=100
```

Install the public dashboard CA (`certs/ca.crt`) in browsers that will open the
dashboard, then visit `https://junge.local`.

## Initialize and unlock

On first visit, initialize the controller in the dashboard:

- Read the one-time setup token from the container log over SSH:
  `docker compose logs --no-color raspi-4b`; it is printed only while the
  encrypted state has not yet been initialized. If the app restarts before
  initialization, use the most recent token.
- Choose a unique master passphrase with at least 16 characters.
- Submit the one-time setup token with the passphrase. This prevents another
  device on the LAN from claiming an uninitialized controller.

The controller derives an encryption key from the master passphrase using
scrypt and encrypts each client's credentials, polling interval, and latest
raw status response with AES-256-GCM. The encrypted file is stored at
`data/controller-state.enc` with restricted file permissions. The passphrase
and key are kept in process memory only; they are not put in `.env`, container
environment variables, or logs.

After any container restart, update, or Pi reboot, open the dashboard and enter
the same master passphrase to unlock the controller and restart polling. Until
then, the UI can show discovered client names, but the controller does not make
API calls. The **Controller sperren** button stops polling and clears the
in-memory state.

Use a strong, unique master passphrase. Losing it makes the encrypted API
credentials, saved status responses, and value history unrecoverable. Recovery
requires SSH: from this directory, stop the app, remove only the encrypted
state file, and start the app again:

```sh
docker compose stop raspi-4b
rm data/controller-state.enc
docker compose start raspi-4b
```

Then use the new one-time setup token and initialize again with the API
credentials. This also discards saved status responses and value history.

The saved state is encrypted, but an attacker with control of a running,
unlocked Pi can access its memory. Python and the operating system do not
guarantee that all copies of secrets are immediately erased from memory.

## Configure clients and inspect status

After unlocking, configure each discovered client separately in its client
card using its gear button. The certificate icon indicates whether a
certificate is installed; hover it for the status. In that client's settings,
enter the ESP32's API username and password, upload its **public server
certificate**, and choose a polling interval from 15 seconds to 3600 seconds
(60 seconds by default). Do not upload a private key. The file is stored
locally at `certs/clients/<CLIENT_ID>.pem`, outside Git. Updating credentials
here changes only the controller's stored credentials; it does not change the
password on the ESP32. Leave both credential fields empty to update only the
polling interval. Sensor visibility and history settings in the dialog are
limited to that same client.

Only clients with saved credentials and an uploaded certificate are polled.
Polling is restricted to HTTPS `GET /api/v1/status`; it uses that client's own
credentials and connects to the IPv4 address from the mDNS announcement.
TLS SNI and certificate hostname verification still use the announced
`<CLIENT_ID>.local` hostname. This avoids depending on the host's DNS resolver
for `.local` names. The client cards load their individual status detail over
AJAX, at the configured per-client interval, without replacing other cards or
their forms. Current sensor values are shown individually according to their
per-value visibility settings; the raw sensor JSON is not shown in the client
cards.

Open a client's **gear** menu to configure only that client's sensor and
actuator values:

- **Aus** hides the value and pauses logging; existing history is retained.
- **Ein** shows the current value and its name without recording history.
- **Ein/Graph** shows the current value and a graph of recorded samples. The
  graph includes a legend and a timestamp/value tooltip when hovering a sample.
- **Tabelle** records samples and shows their timestamps and values in a
  scrollable table.
- **Löschen** deletes that value's history and switches it to **Aus**.
- Graphs and tables keep at most 10–1000 entries per value (100 by default).
  Each value can be shown at 25%, 50%, or 100% of the available card width.
- Actuator values have independent visibility controls: **Im Client anzeigen**
  shows them in the client card, while **Nur in Einstellungen** keeps them out
  of the card but available in the gear menu. This does not change actuator
  behavior on the ESP32.
- Enum actuator settings use a select field in the settings menu. On the client
  card, visible enum values such as the operating mode are shown as a button;
  each click advances to the next advertised option and applies it to the ESP32.
- The default run-on duration can be changed in the client settings. The
  controller validates the advertised range and saves the value on that client.
- If an actuator publishes a `scheduleRules` setting, its ordered rules can be
  edited in the same client settings. Saving sends only those rules to the
  client's HTTPS `POST /api/v1/settings` endpoint, with the client's
  certificate and credentials verified. Mode and default run-on changes use
  the client's existing authenticated HTTPS API. Rules are evaluated when the
  actuator's main mode is `auto`. Per-rule run-on durations are optional and
  only apply to `auto`.

Settings and histories are encrypted in `data/controller-state.enc`.
Collection starts on the next successful status response after selecting
**Ein/Graph**. If a configured value is absent or `null` in a status response,
its card is highlighted as an error.

The dashboard and API-changing forms require HTTPS and same-origin requests.
Per-client API credentials can be replaced from the dashboard while unlocked;
the values are never read back to the browser.

If the encrypted state file was created by an earlier controller version, its
shared API credentials are copied to clients discovered after unlocking. If no
clients are currently discovered, the legacy credentials remain encrypted in
the state and are migrated when a client is discovered. Existing status
responses are retained.

## Updates and backups

Updates replace the container and therefore clear the in-memory key. Unlock
the controller again after deploying an update:

```sh
docker compose up --build -d
```

The following local files are not stored in Git:

- `certs/ca.key` and `certs/server.key`: private keys; keep encrypted backups.
- `certs/ca.crt` and `certs/server.crt`: dashboard CA and certificate.
- `certs/clients/`: public ESP32 certificates.
- `data/controller-state.enc`: encrypted API credentials and latest responses.

Back up the encrypted state file and certificates securely. Preserve the same
CA across reinstalls if you want browser trust to remain valid. Never commit
private keys, the master passphrase, or API credentials.

This encryption protects API credentials and saved status responses, not the
dashboard TLS private keys. `certs/server.key` is needed by Caddy at startup.
The CA signing key `certs/ca.key` is not needed for normal operation and
should be kept in an encrypted offline backup rather than left on the Pi.
