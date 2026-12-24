# HomeNodes controller for Raspberry Pi 4B

This is a clean starting point for the Raspberry Pi 4B controller. Its first
version discovers HTTPS services advertised over mDNS, shows their hostnames
and addresses, and lets an operator store a client's **public server
certificate**. It does not scan IP ranges, call client APIs, or upload private
keys.

## How client hostnames are found

Each HomeNodes ESP32 sets its Wi-Fi hostname and starts mDNS using its
`CLIENT_ID`. For example, a client configured as
`homenodes-ir-relay-env-01` announces the hostname
`homenodes-ir-relay-env-01.local`. The firmware also advertises
`_https._tcp.local` on port 443. This controller listens for those service
announcements and displays their hostname, HTTPS port, and discovered IPv4
addresses.

This finds services on the same multicast-capable local network, not every
device on the LAN. A device that does not advertise HTTPS through mDNS will not
appear. At this stage, an mDNS entry is only a candidate: mDNS does not
authenticate the device, and the controller makes no API call until a later
implementation explicitly does so.

## Configure and start

The app container and Caddy use host networking so mDNS multicast works. The
app listens on `127.0.0.1:8000`; Caddy serves the dashboard on ports 80 and 443.
Create the Pi dashboard certificate and local CA:

```sh
./create-certificates.sh junge
```

Create a strong password for certificate uploads and configure it locally:

```sh
cp .env.example .env
chmod 600 .env
openssl rand -hex 32
nano .env
```

Set `CERTIFICATE_UPLOAD_PASSWORD` in `.env` to the generated value. The upload
form uses HTTP Basic Authentication with username `controller`; the password
is only sent for the same-origin HTTPS upload request.

Install the public dashboard CA (`certs/ca.crt`) in browsers that will open the
dashboard, then start the services:

```sh
docker compose up --build -d
docker compose logs --tail=100
```

Open `https://junge.local`. Upload only the public server certificate exported
from an ESP32; private keys are rejected. Certificates are stored locally in
`certs/clients/<CLIENT_ID>.pem`, a Git-ignored directory. TLS hostname
verification will be required when API calls are added; an upload alone does
not establish that the certificate belongs to the displayed client.

`docker compose down` stops the services without deleting local certificates.
