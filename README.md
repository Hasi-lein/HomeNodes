# HomeNodes

Decentralized home automation with locally autonomous clients, a central
controller, and a focus on energy management.

## Project status

This is an early-stage personal project. The architecture and hardware notes
are evolving, and the ESP32 relay client is a development prototype. It has
not yet been built or tested on hardware.

## Current direction

- A computer on a dedicated automation Wi-Fi network runs the controller
  application in Docker, with a web frontend. PHP/Symfony is the current
  preference.
- The controller searches the network for clients and provides a GUI to inspect
  and configure them. The Venus OS Raspberry Pi is a client, not the controller.
- ESP32 clients use C++ firmware and perform their local control
  autonomously.
- The controller discovers and configures clients over HTTPS/REST. Initial
  authentication is HTTP Basic Authentication over TLS, using
  device-specific credentials.
- Client-to-client links should continue operating without the controller
  after configuration.
- A Raspberry Pi running Venus OS and Node-RED acts as a specialized Victron
  client for the inverter, MPPT charge controller and Tibber-based charging
  control.

## Repository contents

- [`Doku/miro_import.md`](Doku/miro_import.md) — editable English architecture
  draft and hardware notes.
- [`Doku/miro_export.pdf`](Doku/miro_export.pdf) — original Miro PDF export,
  retained as a source reference. The original export is in German and includes
  diagrams of the home's electrical installation.
- [`client/esp_32_climate_controll/`](client/esp_32_climate_controll/) — ESP32-WROOM-32 climate and relay
  prototype; polls Venus OS Node-RED, runs relay logic locally, and exposes
  authenticated HTTPS status/control endpoints.
- [`client/esp_32_terrace_cam/`](client/esp_32_terrace_cam/) — AI-Thinker
  ESP32-CAM client for terrace motion, switched lighting, climate readings and
  authenticated image uploads.
- [`client/esp_32_radar_light/`](client/esp_32_radar_light/) — ESP32-WROOM-32
  client combining a Waveshare HMMD mmWave sensor, DHT20 and a Grove M281
  optocoupler relay, with scheduled light modes and an authenticated HTTPS API.
- [`controller/raspberry_pi_climate/`](controller/raspberry_pi_climate/) —
  Dockerized Python app currently running on a Raspberry Pi 3B; logs room
  climate and battery voltage to JSON Lines and provides a local browser
  dashboard.
- [`client/tests/`](client/tests/) — VS Code REST Client requests for exercising
  client APIs locally.
- [`client/node-red/`](client/node-red/) — Node-RED client flow on Venus OS;
  serves fresh Victron battery voltage and inverter mode to the ESP32.

## ESP32 development in VS Code

Install the **PlatformIO IDE** extension (`platformio.platformio-ide`) from
the VS Code Extensions view. This repository recommends it automatically when
opened in VS Code; accept the workspace recommendation if prompted. No
additional VS Code extension is required for the current Arduino-framework
PlatformIO projects.

PlatformIO installs the selected ESP32 platform, compiler and framework
packages when a project is built for the first time. Open either
`client/esp_32_climate_controll` or `client/esp_32_terrace_cam` to build,
upload and monitor its firmware.

## ESP32 relay prototype

The ESP32 polls the Node-RED endpoint
`GET /homenodes/v1/battery-voltage` over verified HTTPS. It applies local
hysteresis (ON at 53.8 V, OFF at 52.1 V) and a 21 °C thermostat target with a
0.5 °C total hysteresis band, permits heating only 06:00–23:59
Europe/Berlin and only in Victron VE.Bus mode 2 (Inverter Only), and fails OFF
when time or fresh Victron data is unavailable. Its HTTPS API reports status
in client, sensor and actuator groups and lets an authorized caller enable
automatic heating or force it off. Fresh battery voltage is included as a
sensor; inverter mode remains internal and available in USB serial diagnostics. Heater
permission and thermostat target are stored persistently; the default heater
permission is disabled until first enabled through the API. Heater enable,
target temperature and optional API logging can be changed through its
authenticated API. See the relay client README for details.

See [`client/esp_32_climate_controll/README.md`](client/esp_32_climate_controll/README.md) for setup
details. Do not commit `secrets.h`, private keys or real credentials.

## Safety

This repository is not an electrical installation plan. Have mains wiring,
protection, battery installation and switching arrangements reviewed by a
qualified electrician. Keep hardware safety limits local to each client;
network commands must not bypass them.
