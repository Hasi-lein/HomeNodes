# ESP32 client API tests

The `esp32_relay.http`, `esp32_terrace_cam.http`, `esp32_radar_light.http` and
`esp32_ir_relay_env_sensor.http` files contain Visual Studio Code REST Client
requests for the ESP32 HTTPS APIs.

1. Install the **REST Client** extension (`humao.rest-client`) if needed.
2. Open `esp32_relay.http` and set `@host` to the ESP32's mDNS name or IP.
3. Send `GET /api/v1/status` to inspect client health (`client.status` is
   `active`/`error`), named sensor and actuator state, `client.clock`, and
   `client.controlReason`. The actuator status alone reports relay `on`/`off`.
   Fresh battery voltage is exposed as a named sensor. Inverter mode remains
   internal and is available through USB serial diagnostics.
4. Send `POST /api/v1/relay` with `{"state":"on"}` to enable automatic
   control, or `{"state":"off"}` to force the heater off. This permission is
   persistent and restored after reboot; defaults to disabled on first boot.
5. Use `POST /api/v1/settings` to persistently set the thermostat target
   (`{"targetTemperatureC":21}`; 5-35 °C), heater permission
   (`{"heaterEnabled":true}`), or API logging
   (`{"apiLoggingEnabled":true}`). Send exactly one setting per request.

For the terrace camera, open `esp32_terrace_cam.http` and set the host when
prompted. It covers status, timed/automatic/off light modes, automatic camera
mode, and manual three-image capture. Manual capture returns `202 Accepted`;
query status to check progress or upload errors.

For the radar light client, open `esp32_radar_light.http` and set the hostname
if you changed `CLIENT_ID`. It covers status, all four light modes, and
persistent automatic-window settings.

For the PIR relay environment client, open
`esp32_ir_relay_env_sensor.http` and set the hostname if you changed
`CLIENT_ID`. It covers status, all light modes, PIR control and persistent
automatic settings.

An `on` request only enables the automatic control; time, voltage, and
Victron-mode and temperature requirements still apply. The relay itself always
starts off and can only energize after the safety conditions are satisfied.
Keep the heater and mains loads disconnected during initial testing.

The REST Client extension currently does not validate server certificates.
A successful request is not proof of TLS certificate or hostname validation.
For a verified test, use a client configured to trust the ESP32's certificate
while keeping certificate and hostname verification enabled.
