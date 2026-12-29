# ESP32 IR relay environment sensor

This independent PlatformIO project targets an ESP32-WROOM-32. It reads a
digital PIR motion sensor, measures temperature and humidity with a DHT20,
and controls a Seeed Grove Optocoupler Relay M281. It provides the same
authenticated HTTPS API and mobile-first web interface as the radar-light
client, but uses PIR presence detection instead of the mmWave radar.

## Hardware and pins

| ESP32-WROOM-32 | Device | Connection |
| --- | --- | --- |
| 3V3 | DHT20 | VCC |
| GND | PIR, DHT20, M281 | GND |
| GPIO 32 | PIR motion sensor | Digital OUT |
| GPIO 13 | DHT20 | SDA |
| GPIO 14 | DHT20 | SCL |
| 3V3 | M281 | VCC |
| GPIO 27 | M281 | SIG |

The firmware assumes the PIR output is **HIGH while motion is detected**.
Verify the actual sensor's supply voltage and output level. The ESP32 GPIO is
not 5-V tolerant; use a level shifter if the PIR output can exceed 3.3 V.
GPIO 32 is used for PIR input to avoid ESP32 boot-strapping pins.

The relay output is active HIGH and defaults OFF during startup. Check the
M281 pinout, load voltage/current, polarity and load compatibility against the
module datasheet. Disconnect the lighting load during initial firmware tests;
have any mains wiring reviewed by a qualified electrician. PWM dimming is not
implemented.

## Behavior

- The light mode defaults to `off`. API-selected `off`, `on` and `auto` modes
  persist across reboot; `timed` is temporary and starts as `off` after reboot.
- `off` ignores PIR detection; `on` keeps the relay on; `timed` switches on for
  1–1440 minutes and then returns to `auto`.
- In `auto`, the last matching schedule rule determines whether the relay is
  `on`, `off` or sensor-driven (`auto`). Rules are evaluated in array order,
  so a later matching rule overrides an earlier one. Rules can cross midnight;
  start times are inclusive and end times exclusive.
- Outside matching rules, sensor-driven `auto` operation remains active.
  When the PIR output returns LOW, the selected run-on duration starts; a new
  motion event restarts the delay. The default run-on duration is 1 minute.
  An `auto` rule may override it with its own duration; otherwise the default
  is used. Both settings persist in ESP32 NVS.
- The DHT20 is sampled every 10 seconds and does not gate the relay.
- Automatic control requires a synchronized clock. Local PIR and relay control
  continues without Wi-Fi.

PIR modules commonly keep their output HIGH for a configurable hold time after
motion stops. The configured automatic run-on duration starts only after the
PIR output goes LOW, so it is in addition to the PIR module's own hold time.

## API and web interface

Copy `secrets_template.h` to `secrets.h`, then set the Wi-Fi credentials, API
password, NTP server and certificate/key. `secrets.h`, PEM files and private
keys are ignored by Git.

Generate a self-signed HTTPS server certificate with a SAN matching the exact
`CLIENT_ID` in `secrets.h`:

```sh
CLIENT_ID="homenodes-ir-relay-env-01"
openssl req -x509 -newkey rsa:2048 -nodes \
  -keyout ir-relay-env.key -out ir-relay-env.pem -days 825 \
  -subj "/CN=${CLIENT_ID}.local" \
  -addext "subjectAltName=DNS:${CLIENT_ID}.local" \
  -addext "extendedKeyUsage=serverAuth"
```

Paste the certificate and private key into their matching PEM blocks in local
`secrets.h`. Keep the private key private. Trust the certificate in a browser
or API client; do not disable certificate verification.

Open `https://<CLIENT_ID>.local/` for the mobile-first UI. It refreshes status
every five seconds and provides controls for `off`, `on`, `auto`, `timed`, a
default run-on duration, and an ordered list of up to eight schedule rules.
Each rule has a start/end time, an operating mode (`on`, `off` or `auto`), and
an optional run-on duration for `auto`. Sign in with the API credentials when
prompted.

The API uses Basic Authentication over HTTPS:

- `GET /api/v1/status` — device, clock, sensors, actuator state and settings.
  Each sensor reports measurements in a `values` array. The PIR value uses
  type `bool`; DHT20 measurements use type `float`. Values are strings for a
  consistent display format, and are `null` while the DHT20 reading is stale.
  The relay is represented in `actuators[]`; its current state and configurable
  settings are separate. The schedule setting is an ordered array, for example:

  ```json
  {
    "actuators": [{
      "id": "ir-relay-env-light-relay",
      "name": "Lichtrelais",
      "type": "relay",
      "state": {"type": "bool", "value": true},
      "settings": [
        {"id": "mode", "name": "Betriebsmodus", "type": "enum",
         "value": "auto", "options": ["on", "off", "auto"]},
        {"id": "defaultRunOnDurationMinutes", "name": "Standard-Nachlaufzeit",
         "type": "integer", "value": 1, "unit": "min", "min": 0, "max": 1440},
        {"id": "scheduleRules", "name": "Zeitregeln", "type": "schedule",
         "value": [
           {"startTime": "06:00", "endTime": "18:00", "operatingMode": "auto"},
           {"startTime": "18:00", "endTime": "22:00", "operatingMode": "on"},
           {"startTime": "22:00", "endTime": "06:00", "operatingMode": "off"}
         ]}
      ]
    }]
  }
  ```
- `POST /api/v1/light` — `{"mode":"off"}`, `{"mode":"on"}`,
  `{"mode":"auto"}` or `{"mode":"timed","durationMinutes":15}`.
- `POST /api/v1/settings` — the new format is
  `{"defaultRunOnDurationMinutes":1,"scheduleRules":[...]}`. Up to eight rules
  are accepted. An `auto` rule may include `runOnDurationMinutes`; other modes
  must omit it. The former `autoStartHour`, `autoEndHour` and
  `automaticOnDurationMinutes` settings remain accepted for compatibility.
  Legacy stored settings are migrated to an equivalent schedule on boot.

Settings are persisted before they take effect. Invalid requests return HTTP
400; NVS failures return HTTP 503.

## Build and flash

1. Open this directory as a PlatformIO project in VS Code.
2. Copy `secrets_template.h` to `secrets.h` and fill in local settings and PEM
   blocks.
3. Build and upload the `esp32dev` environment.
4. Open the serial monitor at 115200 baud and test the PIR input and relay
   without the lighting load connected.

The HTTPS API and web UI are available after Wi-Fi connects. The mDNS hostname
is `<CLIENT_ID>.local`.
