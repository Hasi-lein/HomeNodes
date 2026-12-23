# ESP32 radar light client

This PlatformIO prototype reads the Waveshare HMMD mmWave Sensor over UART,
reads temperature and relative humidity from a DHT20 over I²C, and switches a
Seeed Grove Optocoupler Relay M281 automatically when the radar reports
presence. It exposes an authenticated HTTPS API for status, light modes and
the automatic time window.

## Behavior

- The selected `off`, `on` or `auto` mode is stored and restored after reboot.
  The time-limited `timed` mode is intentionally not restored; it starts as
  **OFF** after a reboot for safety.
- `off` keeps the relay off, even when the radar detects presence.
- `on` keeps the relay on until another mode is selected or the device reboots.
- `timed` keeps it on for 1–1440 minutes, then switches to `auto`.
- `auto` follows radar presence only inside the configured local-time window,
  then keeps the light on for the configured run-on duration after presence
  ends. The default window is 06:00–22:00 Europe/Berlin and the default run-on
  duration is 1 minute.
- The automatic window and run-on duration are stored in ESP32 NVS. The
  `timed` countdown is not persisted.
- In automatic mode, stale radar data fails off unless the controller is
  already in the configured run-on period after an explicit no-presence event.
- DHT20 readings and radar presence changes are printed to the serial console.
- The DHT20 is sampled every 10 seconds; the relay does not depend on the
  temperature or humidity reading.
- The API and automatic schedule need Wi-Fi and a synchronized clock. Local
  radar control continues if Wi-Fi disconnects; Auto fails off when the clock
  is invalid or radar state is stale outside an active run-on period.

The HMMD module's default normal mode sends text lines at 115200 baud. This
prototype reads the `Range <gate>` and `ON`/`OFF` lines; it does not change the
sensor configuration. If the sensor was previously configured for binary
report/debug mode, restore its normal mode with the Waveshare configuration
tool before testing.

## PWM and relay output

The firmware uses the M281 as a binary on/off output; PWM is deliberately not
enabled. An optocoupled MOSFET relay may switch faster than a mechanical relay,
but PWM suitability still depends on the M281 switching limits, the exact load,
and its inrush/thermal behavior. Do not use it to dim a lamp or switch a load
with PWM until those specifications and the load type have been verified.

## Hardware

Use an ESP32-WROOM-32 development board. Power the HMMD module from **3.3 V
only**; do not connect its 3V3 input to 5 V. Share GND between all modules.

| ESP32-WROOM-32 | Device | Connection |
| --- | --- | --- |
| 3V3 | HMMD mmWave Sensor | 3V3 |
| GND | HMMD, DHT20, relay module | GND |
| GPIO 16 (UART2 RX) | HMMD | TX |
| GPIO 17 (UART2 TX) | HMMD | RX |
| GPIO 13 | DHT20 | SDA |
| GPIO 14 | DHT20 | SCL |
| 3V3 | Relay module | VCC |
| GPIO 27 | Grove M281 | SIG |

HMMD OT2 is not used; presence is read from UART. This assumes the relay
module input is active HIGH. Verify the M281 pinout, load voltage/current,
polarity and load compatibility against its current datasheet. The isolated
output side must be wired according to the particular load. Keep mains loads
disconnected during firmware testing and have any mains wiring reviewed by a
qualified electrician.

## API setup

Copy the template, then set Wi-Fi credentials, `CLIENT_ID`, `NTP_SERVER`, a
unique API password, and the HTTPS certificate and private key:

```sh
cp secrets_template.h secrets.h
```

`secrets.h` is ignored by Git. Do not commit it or the private key. The server
certificate's Subject Alternative Name must include `<CLIENT_ID>.local`.

The API uses HTTP Basic Authentication over HTTPS. Certificate verification
must remain enabled in callers. The ESP advertises `_https._tcp` using mDNS.
After connecting to Wi-Fi, the serial monitor prints its hostname and HTTPS
server status.

### Mobile web interface

Open `https://<CLIENT_ID>.local/` in a browser. The page uses the same HTTPS
certificate and HTTP Basic Authentication as the API; trust the configured
server certificate in the browser and sign in with the API credentials. The
mobile-first interface refreshes status every five seconds and provides
controls for all light modes, the timed duration, the automatic window and
the automatic run-on duration.

### `GET /api/v1/status`

Returns client health and advertised methods, local clock status, light mode,
schedule, radar presence, DHT20 readings and physical relay status.

### `POST /api/v1/light`

Select one light mode. `off`, `on` and `auto` are stored and restored after a
reboot. `timed` is temporary: after a reboot the light starts in `off`, even
if its countdown had not finished.

```json
{"mode":"off"}
{"mode":"on"}
{"mode":"timed","durationMinutes":15}
{"mode":"auto"}
```

### `POST /api/v1/settings`

Persistently set either the automatic window or the automatic run-on duration.
The window uses whole hours from 0 to 23; its start and end hour must differ.
Windows crossing midnight are supported. The run-on duration accepts 1–1440
minutes and starts when radar presence ends; new presence resets it.

```json
{"autoStartHour":6,"autoEndHour":22}
```

```json
{"automaticOnDurationMinutes":1}
```

Settings are written to NVS before they are applied. The API returns the
current status document after successful changes. Invalid requests return
HTTP 400; changes return HTTP 503 if NVS is unavailable or cannot be written.
`GET /api/v1/status` reports the selected mode, automatic window and run-on
duration.

## Build, flash and monitor

Generate a self-signed HTTPS server certificate on the development computer.
Set `CLIENT_ID` to exactly the value in your local `secrets.h` (without
`.local`):

```sh
CLIENT_ID="your-client-id"
openssl req -x509 -newkey rsa:2048 -nodes \
  -keyout radar-light.key -out radar-light.pem -days 825 \
  -subj "/CN=${CLIENT_ID}.local" \
  -addext "subjectAltName=DNS:${CLIENT_ID}.local" \
  -addext "extendedKeyUsage=serverAuth"
```

Paste the contents of `radar-light.pem` and `radar-light.key` into their
matching PEM blocks in local `secrets.h`. Keep the `.key` file private and
remove it securely after transferring it to the ESP configuration. Copy the
public certificate to the controller's trusted certificate directory when
integrating this client there.

Open this directory in VS Code with the PlatformIO IDE extension. Build and
upload the `esp32dev` environment, then open the serial monitor at 115200 baud.
The output includes messages such as:

```text
Radar: presence detected (range gate 4)
Relay ON
DHT20: 21.75 C, 48.20 % RH
Radar: no presence
Relay OFF
```

Connect the ESP32 and sensors before powering up. The serial monitor reports
sensor errors, Wi-Fi connection and HTTPS server startup. Leave the lighting
load disconnected for the first relay tests.

## Sensor reference

- [Waveshare HMMD mmWave Sensor documentation](https://www.waveshare.com/wiki/HMMD_mmWave_Sensor)
- [Climate client DHT20 and relay wiring](../esp_32_climate_controll/README.md#hardware)

The HMMD module uses 115200 baud, 8-N-1 by default, and its normal mode emits
the distance-gate and presence text lines used by this prototype.
