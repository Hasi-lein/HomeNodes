# Raspberry Pi room-climate client

This Dockerized Python client polls the ESP32 relay's authenticated HTTPS
status endpoint once per minute, reads its fresh DHT20 temperature,
relative-humidity and battery-voltage values, and appends timestamped
measurements to a JSON Lines file. It serves an HTTPS browser dashboard that
opens on the client list; each expanded client card contains its current
readings, controls and history graph. The Pi does not connect to the sensor over
I²C.

The target is a Raspberry Pi running 64-bit Raspberry Pi OS. The dashboard
is available on the local network at `https://junge.local`.

## Connect to the Pi over SSH

From the HomeNodes Mac, connect with the dedicated private key:

```sh
ssh -o IdentitiesOnly=yes -i ~/.ssh/homenodes_junge junge@junge.local
```

Use `homenodes_junge` (the private key), not `homenodes_junge.pub`. The key
was created without a passphrase, so this command should not ask for one. The
Pi account is `junge`; `junge.local` is its hostname on the home network.

## Install Docker on the Pi

Install Docker Engine using Docker's official convenience script:

```sh
curl -fsSL https://get.docker.com -o /tmp/get-docker.sh
sudo sh /tmp/get-docker.sh
rm /tmp/get-docker.sh
sudo usermod -aG docker "$USER"
```

Log out of SSH and reconnect so the new group membership applies. Verify the
installation:

```sh
docker run --rm hello-world
docker compose version
```

## Copy the project code to the Pi

The Docker commands above install Docker, not the HomeNodes application. Fetch
the repository on the Pi before configuring or starting the app:

```sh
sudo apt update
sudo apt install -y git rsync
git clone https://github.com/Hasi-lein/HomeNodes.git /home/junge/HomeNodes
cd /home/junge/HomeNodes/controller/raspberry_pi_climate
```

For later updates, run `git pull --ff-only` from `/home/junge/HomeNodes` and
rebuild the app as described below. Only committed and pushed changes are
available through GitHub; push local changes from the Mac before pulling them
onto the Pi. Runtime files such as `.env`, `certs/` and `data/` are not stored
in Git and must be configured or created separately.

## Configure the ESP32 API and HTTPS certificates

The controller automatically discovers HomeNodes ESP32 clients that advertise
`_https._tcp.local` with a `CLIENT_ID.local` hostname. Both containers use the
Pi's host network so the app can receive mDNS multicast; Flask listens only on
`127.0.0.1:8000`, and Caddy serves the dashboard on ports 80 and 443. No
per-device IP address or DHCP reservation is needed.

The known climate and terrace-camera clients keep their credentials and
trusted public certificates in `.env` and `certs/`. A newly discovered device
appears in the dashboard as **Entdeckt · nicht eingerichtet** until its API
credentials and certificate are configured. It is not contacted or controlled
before that setup. The TLS certificate is verified for the discovered
`CLIENT_ID.local` hostname; certificate checks are never disabled.

Copy the ESP32's **public server certificate** from the Mac to the Pi. The
`certs/` directory is ignored by Git, so create it on the Pi before copying.
Run these commands on the Mac from the HomeNodes repository:

```sh
ssh -o IdentitiesOnly=yes -i ~/.ssh/homenodes_junge junge@junge.local \
  'mkdir -p /home/junge/HomeNodes/controller/raspberry_pi_climate/certs'
rsync -av -e 'ssh -o IdentitiesOnly=yes -i ~/.ssh/homenodes_junge' \
  client/esp_32_climate_controll/esp32-relay-cert.pem \
  junge@junge.local:/home/junge/HomeNodes/controller/raspberry_pi_climate/certs/
```

The certificate file is local and ignored by Git; it must already exist in
`client/esp_32_climate_controll/`. Do not copy the ESP32 private key. `rsync`
can be reused in a deployment script to synchronize additional files; both the
Mac and Pi need to have `rsync` installed.

On the Pi, create the application configuration from the template:

```sh
cd /home/junge/HomeNodes/controller/raspberry_pi_climate
cp .env.example .env
chmod 600 .env
nano .env
```

Set `ESP32_API_PASSWORD` to the password configured as `ESP_API_PASSWORD` in
the ESP32 firmware's local `secrets.h`. Do not paste the password into chat or
commit `.env`. The camera API credentials and upload credentials are configured
there as well.

For each additional discovered client, add an entry to the ignored
`config/clients.json` and copy only that ESP32's **public server certificate**
to `certs/clients/<CLIENT_ID>.pem`. For example:

```sh
mkdir -p config certs/clients
cp config/clients.json.example config/clients.json
chmod 600 config/clients.json
nano config/clients.json
```

Replace the example ID, display name, API username, and API password with the
values configured on the ESP32. Transfer its public certificate into the
matching file under `certs/clients/`; never copy a private key. Restart the
controller after changing the local JSON or certificates:

```sh
docker compose restart climate
```

The discovered-client dashboard provides controls for supported relay, light,
schedule, and timed-light methods. API requests are restricted to the known
HomeNodes method paths and validated payloads.

Create a local certificate authority and an HTTPS server certificate for the
Pi's dashboard hostname:

```sh
./create-certificates.sh junge
```

The script creates server and CA private keys in the ignored `certs/`
directory. Keep `certs/ca.key` private; only copy `certs/ca.crt` to browser
devices you control. Install that public CA as a trusted root certificate on
each device that will visit the dashboard, then browse to `https://junge.local`.
The dashboard certificate is for `junge` and `junge.local`, not the Pi's IP
address.

To copy the public dashboard CA certificate to a Mac, run:

```sh
scp junge@junge:HomeNodes/controller/raspberry_pi_climate/certs/ca.crt \
  ~/Downloads/homenodes-ca.crt
```

On macOS, import it into the **System** keychain with **Keychain Access**, open
the **HomeNodes Local CA** certificate, expand **Trust**, set **When using this
certificate** to **Always Trust**, and confirm.

## Start and operate the app

On the Pi:

```sh
cd /home/junge/HomeNodes/controller/raspberry_pi_climate
docker compose up --build -d
docker compose logs -f
```

The Python service polls the ESP32 once per minute. It logs API, TLS, stale
sensor and JSON errors explicitly and does not record a failed sample. The
chart's hover tooltip shows the Pi's UTC request time and the returned
temperature and humidity. The dashboard lists the configured ESP32 clients.
Each client's expandable card includes its graph; the terrace-camera card also
shows the latest temperature and humidity. The camera's DHT20 is polled once
per minute and valid readings are stored independently from the room-climate
history. Expand a client to inspect its complete status response and use the
methods it advertises. The climate controller supports heater permission and
target-temperature controls; the terrace camera supports light modes,
automatic/manual capture, and an image gallery served from the Pi. The dashboard
also shows the latest fresh battery voltage reported by the climate ESP32.
Accepted temperature targets are 5–35 °C.
The API credentials stay on the Pi and are never sent to the browser.
The battery tile remains `—` until the ESP32 is running firmware that includes
the battery-voltage sensor in its status response.
The chart plots battery voltage on its own scale and includes it in the hover
tooltip; historic records without a voltage value simply omit that series.

The JSON Lines archive is stored at `data/readings.jsonl`. Each line is one
measurement with an ISO-8601 UTC sample time, temperature, humidity and (when
available) battery voltage. Up to
the latest **10,000** records are retained for the API and graph. To reduce SD
card writes, the file is compacted atomically in batches: it can grow by up to
1,000 entries past the retention target before it is rewritten with the newest
10,000. At a one-minute interval, the archive holds about seven days of
history.
Terrace-camera measurements are stored separately in
`data/camera-readings.jsonl`, with the same 10,000-record retention limit.
Charts inside a client card are loaded only while that card is expanded.

For terrace-camera uploads, set `CAMERA_UPLOAD_USERNAME` and
`CAMERA_UPLOAD_PASSWORD` in the Pi's ignored `.env` file to the same values as
`IMAGE_UPLOAD_HTTP_USER` and `IMAGE_UPLOAD_HTTP_PASSWORD` in the camera's local
`secrets.h`. Configure the camera to send images directly to
`https://junge.local/api/v1/camera/image`; trust the Pi's public local CA
certificate (`certs/ca.crt`) in `IMAGE_UPLOAD_CA_CERTIFICATE_PEM`. The upload
route requires HTTP Basic Authentication, accepts a JPEG multipart field named
`image` (up to 10 MiB), and atomically stores each image in `data/camera/`.

To display and control the terrace camera in the dashboard, set
`CAMERA_STATUS_URL` to
`https://homenodes-terrace-cam-01.local/api/v1/status`, and
`CAMERA_API_USER`/`CAMERA_API_PASSWORD` to the camera's `ESP_API_USER` and
`ESP_API_PASSWORD`. Copy only `ESP_SERVER_CERTIFICATE_PEM` from the camera's
local `secrets.h` into the ignored
`certs/homenodes-terrace-cam-cert.pem`. The app uses that certificate to call
the camera API over verified HTTPS.

The terrace-camera gallery includes a YOLO button. In the default Compose
configuration it is disabled. On a suitable 64-bit host, enable inference with
the optional image stage:

```sh
docker compose -f compose.yaml -f compose.yolo.yaml up --build -d climate
```

This installs Ultralytics YOLO26n, which downloads its model on first use and
caches it under `/data/home`. A Raspberry Pi 3B has limited memory and may run
inference slowly or fail under load; a Pi 4 or stronger host is recommended.
Ultralytics is AGPL-3.0 licensed; review its license before distributing this
integration.

Useful commands:

```sh
docker compose ps
docker compose logs --tail=100
docker compose restart
docker compose down
```

`docker compose down` preserves `data/readings.jsonl`; do not delete the
`data/` directory if you want to retain measurements.

## Dashboard and API

- `/` — expandable client cards with per-device graphs for 1 hour, 6 hours,
  24 hours, 7 days or 30 days.
- `/api/v1/status` — app health and latest saved reading.
- `/api/v1/readings?hours=24` — room-climate readings for a supported period.
- `/api/v1/readings?clientId=homenodes-terrace-cam-01&hours=24` — terrace
  temperature and humidity history.
- `/api/v1/clients` — live status, properties and advertised methods for
  the room climate controller and terrace camera.
- `POST /api/v1/clients/<client-id>/method` — invoke a validated, advertised
  ESP32 method through the Pi.
- `GET /api/v1/camera/images` — list the latest saved camera images.
- `POST /api/v1/camera/images/<filename>/recognize` — run YOLO, replace the
  image with its annotated result and append detected class names to its
  filename.
- `DELETE /api/v1/camera/images` — delete all saved JPEG images.
- `DELETE /api/v1/camera/images/<filename>` — delete one saved JPEG image.
- `POST /api/v1/heater/target` — update the persistent ESP32 setpoint with
  `{"targetTemperatureC":22.5}`.
- `POST /api/v1/camera/image` — authenticated multipart JPEG upload from the
  terrace camera; images are stored in `data/camera/`.

The browser HTTPS certificate encrypts traffic and verifies the dashboard
server after its CA is trusted. It does not authenticate users. Keep the
dashboard on a trusted home network and do not expose it to the internet.
The setpoint endpoint is available to clients on that network; ESP32 API
credentials remain server-side, and only the target-temperature setting is
forwarded.

## Local checks

Run tests without Pi hardware:

```sh
python3 -m unittest discover -s tests
```

Tests cover ESP32 response parsing, stale/invalid sensor data, JSON Lines
retention, camera image uploads, client status and validated client controls.
