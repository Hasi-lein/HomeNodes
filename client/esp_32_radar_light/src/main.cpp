#include <Arduino.h>
#include <ArduinoJson.h>
#include <ESPmDNS.h>
#include <HardwareSerial.h>
#include <Preferences.h>
#include <WiFi.h>
#include <Wire.h>
#include <esp_https_server.h>
#include <mbedtls/base64.h>

#include <cmath>
#include <cstdlib>
#include <ctime>
#include <cstring>

#include "secrets.h"

namespace {

constexpr uint8_t RELAY_PIN = 27;
constexpr uint8_t RELAY_ON_LEVEL = HIGH;
constexpr uint8_t RELAY_OFF_LEVEL = LOW;

constexpr uint8_t DHT20_SDA_PIN = 13;
constexpr uint8_t DHT20_SCL_PIN = 14;
constexpr uint8_t DHT20_I2C_ADDRESS = 0x38;

constexpr uint8_t RADAR_RX_PIN = 16;
constexpr uint8_t RADAR_TX_PIN = 17;
constexpr uint32_t RADAR_BAUD_RATE = 115200;
constexpr size_t RADAR_LINE_BUFFER_SIZE = 48;

constexpr unsigned long WIFI_RETRY_INTERVAL_MS = 10000;
constexpr unsigned long SENSOR_POLL_INTERVAL_MS = 10000;
constexpr unsigned long RADAR_STALE_TIMEOUT_MS = 2000;
constexpr unsigned long MAX_SENSOR_DATA_AGE_MS = 30000;
constexpr unsigned long HTTP_TIMEOUT_MS = 5000;
constexpr size_t MAX_AUTH_HEADER_LENGTH = 160;
constexpr size_t MAX_REQUEST_BODY_LENGTH = 128;
constexpr uint16_t MIN_TIMED_MINUTES = 1;
constexpr uint16_t MAX_TIMED_MINUTES = 1440;
constexpr char SETTINGS_NAMESPACE[] = "radarlight";
constexpr char TIME_ZONE[] = "CET-1CEST,M3.5.0,M10.5.0/3";

const char WEB_UI_HTML[] PROGMEM = R"HTML(
<!doctype html>
<html lang="de">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <meta name="color-scheme" content="light dark">
  <title>HomeNodes · Radarlicht</title>
  <style>
    :root {
      font-family: system-ui, -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif;
      color: #17212b;
      background: #edf2f6;
      font-synthesis: none;
      text-rendering: optimizeLegibility;
      --accent: #176b55;
      --border: #d7e0e7;
      --muted: #586875;
    }
    * { box-sizing: border-box; }
    body { margin: 0; min-width: 320px; }
    header {
      padding: 1.5rem 1rem 1rem;
      color: #fff;
      background: #123b35;
    }
    .head, main { width: min(100%, 920px); margin: 0 auto; }
    .head { display: flex; align-items: center; justify-content: space-between; gap: 1rem; }
    .eyebrow { margin: 0 0 .25rem; color: #c1e6d9; font-size: .78rem; letter-spacing: .08em; text-transform: uppercase; }
    h1 { margin: 0; font-size: clamp(1.6rem, 6vw, 2.2rem); }
    header p { margin: .4rem 0 0; color: #d7e9e3; }
    main { padding: 1rem; }
    .layout { display: grid; gap: 1rem; }
    .card {
      min-width: 0;
      padding: 1rem;
      border: 1px solid var(--border);
      border-radius: 1rem;
      background: #fff;
      box-shadow: 0 2px 8px #1830400b;
    }
    h2 { margin: 0 0 .85rem; font-size: 1.12rem; }
    h3 { margin: 0 0 .65rem; font-size: .98rem; }
    .mode-buttons { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: .6rem; }
    button {
      min-height: 2.75rem;
      padding: .65rem .85rem;
      border: 1px solid var(--accent);
      border-radius: .7rem;
      color: #fff;
      background: var(--accent);
      font: inherit;
      font-weight: 650;
      cursor: pointer;
    }
    button.secondary { color: var(--accent); background: #fff; }
    button[aria-pressed="true"] { outline: 3px solid #8bcdb7; outline-offset: 2px; }
    button:disabled { opacity: .6; cursor: wait; }
    form { display: grid; gap: .65rem; margin-top: 1rem; }
    label { display: grid; gap: .35rem; font-weight: 600; }
    input {
      width: 100%;
      min-height: 2.75rem;
      padding: .55rem .7rem;
      border: 1px solid #9aabb7;
      border-radius: .6rem;
      background: #fff;
      color: #17212b;
      font: inherit;
    }
    .form-row { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: .65rem; }
    .hint, .updated { margin: .65rem 0 0; color: var(--muted); font-size: .88rem; }
    #notice { min-height: 1.5rem; margin: .8rem 0 0; font-weight: 600; }
    #notice.error { color: #a32121; }
    #notice.success { color: var(--accent); }
    .values { display: grid; grid-template-columns: repeat(auto-fit, minmax(145px, 1fr)); gap: .65rem; }
    .value {
      min-width: 0;
      padding: .7rem;
      border-radius: .65rem;
      background: #f1f5f7;
    }
    .value dt { color: var(--muted); font-size: .8rem; overflow-wrap: anywhere; }
    .value dd { margin: .2rem 0 0; font-weight: 650; overflow-wrap: anywhere; }
    #details { display: grid; gap: .8rem; }
    .details-card { padding: .85rem; border: 1px solid var(--border); border-radius: .8rem; }
    .empty { color: var(--muted); }
    @media (min-width: 680px) {
      header { padding: 2rem 1.5rem 1.25rem; }
      main { padding: 1.5rem; }
      .layout { grid-template-columns: 1fr 1fr; align-items: start; }
      .wide { grid-column: 1 / -1; }
      .mode-buttons { grid-template-columns: repeat(4, minmax(0, 1fr)); }
    }
    @media (prefers-color-scheme: dark) {
      :root { color: #e6edf2; background: #11191f; --border: #33434d; --muted: #b0bec7; }
      .card, input { color: #e6edf2; background: #1b272f; }
      button.secondary { color: #a8e0cd; background: #1b272f; }
      .value { background: #26343d; }
    }
  </style>
</head>
<body>
  <header>
    <div class="head">
      <div>
        <p class="eyebrow">HomeNodes · ESP32</p>
        <h1>Radarlicht</h1>
        <p>Steuerung und Gerätestatus</p>
      </div>
      <button id="refresh" class="secondary" type="button">Aktualisieren</button>
    </div>
  </header>
  <main>
    <p id="notice" role="status" aria-live="polite">Lade Gerätestatus …</p>
    <p id="updated" class="updated"></p>
    <div class="layout">
      <section class="card">
        <h2>Lichtmodus</h2>
        <div class="mode-buttons">
          <button type="button" data-mode="off">Aus</button>
          <button type="button" data-mode="on">Dauerhaft an</button>
          <button type="button" data-mode="auto">Auto</button>
        </div>
        <form id="timed-form">
          <label for="timed-minutes">Einschaltdauer (Minuten)</label>
          <input id="timed-minutes" name="durationMinutes" type="number" min="1" max="1440" step="1" value="15" required>
          <button type="submit" class="secondary">Zeitbegrenzt einschalten</button>
        </form>
        <p class="hint">Der Timer-Modus kehrt nach Ablauf zu Auto zurück. Nach einem Neustart startet ein aktiver Timer sicherheitshalber mit Aus.</p>
      </section>

      <section class="card">
        <h2>Automatik einstellen</h2>
        <form id="window-form">
          <h3>Aktivzeit (Europe/Berlin)</h3>
          <div class="form-row">
            <label for="start-hour">Von (Stunde)
              <input id="start-hour" name="autoStartHour" type="number" min="0" max="23" step="1" required>
            </label>
            <label for="end-hour">Bis (Stunde)
              <input id="end-hour" name="autoEndHour" type="number" min="0" max="23" step="1" required>
            </label>
          </div>
          <button type="submit" class="secondary">Zeitfenster speichern</button>
        </form>
        <form id="auto-duration-form">
          <label for="auto-minutes">Nachlaufzeit nach letzter Präsenz (Minuten)
            <input id="auto-minutes" name="automaticOnDurationMinutes" type="number" min="1" max="1440" step="1" required>
          </label>
          <button type="submit" class="secondary">Nachlaufzeit speichern</button>
        </form>
      </section>

      <section class="card wide">
        <h2>Alle Statuswerte</h2>
        <div id="details" aria-live="polite"><p class="empty">Noch keine Statusdaten empfangen.</p></div>
      </section>
    </div>
  </main>
  <script>
    const notice = document.getElementById("notice");
    const details = document.getElementById("details");
    let hasLoadedSettings = false;

    function showNotice(message, kind) {
      notice.textContent = message;
      notice.className = kind || "";
    }

    async function request(path, options) {
      const response = await fetch(path, {
        credentials: "same-origin",
        cache: "no-store",
        ...options
      });
      if (!response.ok) {
        let error = "HTTP " + response.status;
        try {
          const body = await response.json();
          if (body.error) error = body.error;
        } catch (_) {
          // Keep the HTTP status when the server does not return JSON.
        }
        throw new Error(error);
      }
      return response.json();
    }

    function displayValue(value) {
      if (value === null || value === undefined || value === "") return "—";
      if (typeof value === "boolean") return value ? "Ja" : "Nein";
      if (typeof value === "object") return JSON.stringify(value);
      return String(value);
    }

    function addValue(parent, label, value) {
      const item = document.createElement("div");
      item.className = "value";
      const term = document.createElement("dt");
      term.textContent = label;
      const description = document.createElement("dd");
      description.textContent = displayValue(value);
      item.append(term, description);
      parent.append(item);
    }

    function addGroup(parent, title, values, excludedKeys) {
      if (!values || typeof values !== "object") return;
      const section = document.createElement("section");
      section.className = "details-card";
      const heading = document.createElement("h3");
      heading.textContent = title;
      const list = document.createElement("dl");
      list.className = "values";
      for (const [key, value] of Object.entries(values)) {
        if (!excludedKeys.includes(key)) addValue(list, key, value);
      }
      if (list.childElementCount) {
        section.append(heading, list);
        parent.append(section);
      }
    }

    function renderStatus(status) {
      details.replaceChildren();
      const client = status.client || {};
      const light = status.light || {};
      addGroup(details, "Gerät", client, ["clock"]);
      addGroup(details, "Uhr", client.clock, []);
      addGroup(details, "Licht", light, ["automaticWindow"]);
      addGroup(details, "Automatisches Zeitfenster", light.automaticWindow, []);
      for (const sensor of status.sensors || []) {
        addGroup(details, sensor.name || sensor.id || "Sensor", sensor, []);
      }
      for (const actuator of status.actuators || []) {
        addGroup(details, actuator.name || actuator.id || "Aktor", actuator, []);
      }

      document.querySelectorAll("[data-mode]").forEach((button) => {
        button.setAttribute("aria-pressed", String(button.dataset.mode === light.mode));
      });
      if (!hasLoadedSettings && light.automaticWindow) {
        document.getElementById("start-hour").value = light.automaticWindow.startHour ?? "";
        document.getElementById("end-hour").value = light.automaticWindow.endHour ?? "";
        document.getElementById("auto-minutes").value = light.automaticOnDurationMinutes ?? 1;
        hasLoadedSettings = true;
      }
      document.getElementById("updated").textContent =
        "Zuletzt aktualisiert: " + new Date().toLocaleTimeString();
    }

    async function refreshStatus() {
      try {
        renderStatus(await request("/api/v1/status"));
        if (notice.textContent.startsWith("Lade")) showNotice("Status aktuell.", "success");
      } catch (error) {
        showNotice("Status konnte nicht geladen werden: " + error.message, "error");
      }
    }

    async function submitJson(path, payload, successMessage) {
      showNotice("Änderung wird gespeichert …");
      try {
        const status = await request(path, {
          method: "POST",
          headers: { "Content-Type": "application/json", "Accept": "application/json" },
          body: JSON.stringify(payload)
        });
        if (path === "/api/v1/settings") hasLoadedSettings = false;
        renderStatus(status);
        showNotice(successMessage, "success");
      } catch (error) {
        showNotice("Änderung fehlgeschlagen: " + error.message, "error");
      }
    }

    document.querySelectorAll("[data-mode]").forEach((button) => {
      button.addEventListener("click", () => {
        submitJson("/api/v1/light", { mode: button.dataset.mode }, "Lichtmodus gespeichert.");
      });
    });

    document.getElementById("timed-form").addEventListener("submit", (event) => {
      event.preventDefault();
      const minutes = Number(event.currentTarget.elements.durationMinutes.value);
      if (!Number.isInteger(minutes) || minutes < 1 || minutes > 1440) {
        showNotice("Die Einschaltdauer muss zwischen 1 und 1440 Minuten liegen.", "error");
        return;
      }
      submitJson("/api/v1/light", { mode: "timed", durationMinutes: minutes }, "Zeitmodus aktiviert.");
    });

    document.getElementById("window-form").addEventListener("submit", (event) => {
      event.preventDefault();
      const start = Number(event.currentTarget.elements.autoStartHour.value);
      const end = Number(event.currentTarget.elements.autoEndHour.value);
      if (!Number.isInteger(start) || !Number.isInteger(end) ||
          start < 0 || start > 23 || end < 0 || end > 23 || start === end) {
        showNotice("Stunden müssen 0–23 sein; Start und Ende müssen verschieden sein.", "error");
        return;
      }
      submitJson("/api/v1/settings", { autoStartHour: start, autoEndHour: end }, "Zeitfenster gespeichert.");
    });

    document.getElementById("auto-duration-form").addEventListener("submit", (event) => {
      event.preventDefault();
      const minutes = Number(event.currentTarget.elements.automaticOnDurationMinutes.value);
      if (!Number.isInteger(minutes) || minutes < 1 || minutes > 1440) {
        showNotice("Die Nachlaufzeit muss zwischen 1 und 1440 Minuten liegen.", "error");
        return;
      }
      submitJson("/api/v1/settings", { automaticOnDurationMinutes: minutes }, "Nachlaufzeit gespeichert.");
    });

    document.getElementById("refresh").addEventListener("click", refreshStatus);
    refreshStatus();
    window.setInterval(() => {
      if (!document.hidden) refreshStatus();
    }, 5000);
  </script>
</body>
</html>
)HTML";

enum class LightMode : uint8_t {
  Off,
  On,
  Timed,
  Auto,
};

struct RuntimeState {
  LightMode lightMode;
  bool relayIsOn;
  bool hasRadarState;
  bool radarPresenceDetected;
  int radarDistanceGate;
  unsigned long lastRadarStateAt;
  bool hasDht20Data;
  float temperatureC;
  float relativeHumidityPercent;
  unsigned long dht20DataReceivedAt;
  unsigned long timedDeadline;
  uint16_t autoStartHour;
  uint16_t autoEndHour;
  uint16_t automaticOnDurationMinutes;
  bool hasAutomaticOffTime;
  unsigned long automaticOffStartedAt;
};

HardwareSerial radarSerial(2);
Preferences settingsStore;
portMUX_TYPE stateMux = portMUX_INITIALIZER_UNLOCKED;
RuntimeState state = {
    LightMode::Off, false, false, false, -1, 0,
    false, 0.0F, 0.0F, 0, 0, 6, 22, 1, false, 0};
LightMode persistedLightMode = LightMode::Off;
httpd_handle_t httpsServer = nullptr;
String basicAuthHeader;
char radarLine[RADAR_LINE_BUFFER_SIZE] = {};
size_t radarLineLength = 0;
bool radarLineOverflow = false;
bool dht20Initialized = false;
bool settingsStorageReady = false;
bool mdnsStarted = false;
bool wasWiFiConnected = false;
unsigned long lastSensorPollAt = 0;
unsigned long lastWiFiRetryAt = 0;

bool getSynchronizedLocalTime(struct tm* localTime) {
  const time_t now = time(nullptr);
  if (now < 1704067200) {
    return false;
  }
  return localtime_r(&now, localTime) != nullptr;
}

uint8_t dht20Crc8(const uint8_t* data, size_t length) {
  uint8_t crc = 0xFF;
  for (size_t i = 0; i < length; ++i) {
    crc ^= data[i];
    for (uint8_t bit = 0; bit < 8; ++bit) {
      crc = (crc & 0x80) != 0
                ? static_cast<uint8_t>((crc << 1) ^ 0x31)
                : static_cast<uint8_t>(crc << 1);
    }
  }
  return crc;
}

bool initializeDht20() {
  Wire.beginTransmission(DHT20_I2C_ADDRESS);
  if (Wire.endTransmission() != 0) {
    Serial.println("DHT20 not detected at I2C address 0x38.");
    return false;
  }

  Wire.beginTransmission(DHT20_I2C_ADDRESS);
  Wire.write(0xBE);
  Wire.write(0x08);
  Wire.write(0x00);
  if (Wire.endTransmission() != 0) {
    Serial.println("Could not initialize the DHT20 sensor.");
    return false;
  }
  delay(10);
  Serial.println("DHT20 initialized.");
  return true;
}

bool readDht20(float& temperatureC, float& humidityPercent) {
  Wire.beginTransmission(DHT20_I2C_ADDRESS);
  Wire.write(0xAC);
  Wire.write(0x33);
  Wire.write(0x00);
  if (Wire.endTransmission() != 0) {
    Serial.println("DHT20 measurement command failed.");
    return false;
  }

  delay(80);
  if (Wire.requestFrom(DHT20_I2C_ADDRESS, static_cast<uint8_t>(7)) != 7) {
    Serial.println("DHT20 returned an incomplete measurement.");
    while (Wire.available()) {
      Wire.read();
    }
    return false;
  }

  uint8_t data[7];
  for (uint8_t& value : data) {
    value = static_cast<uint8_t>(Wire.read());
  }
  if ((data[0] & 0x80) != 0 || (data[0] & 0x08) == 0) {
    Serial.println("DHT20 returned a busy or uncalibrated sample.");
    return false;
  }
  if (dht20Crc8(data, 6) != data[6]) {
    Serial.println("DHT20 measurement checksum failed.");
    return false;
  }

  const uint32_t rawHumidity =
      (static_cast<uint32_t>(data[1]) << 12) |
      (static_cast<uint32_t>(data[2]) << 4) | (data[3] >> 4);
  const uint32_t rawTemperature =
      (static_cast<uint32_t>(data[3] & 0x0F) << 16) |
      (static_cast<uint32_t>(data[4]) << 8) | data[5];
  humidityPercent =
      static_cast<float>(rawHumidity) * 100.0F / 1048576.0F;
  temperatureC =
      static_cast<float>(rawTemperature) * 200.0F / 1048576.0F - 50.0F;

  return std::isfinite(temperatureC) && std::isfinite(humidityPercent) &&
         temperatureC >= -40.0F && temperatureC <= 80.0F &&
         humidityPercent >= 0.0F && humidityPercent <= 100.0F;
}

void pollDht20() {
  if (!dht20Initialized) {
    dht20Initialized = initializeDht20();
    if (!dht20Initialized) {
      return;
    }
  }

  float temperatureC = 0.0F;
  float humidityPercent = 0.0F;
  if (!readDht20(temperatureC, humidityPercent)) {
    dht20Initialized = false;
    return;
  }
  portENTER_CRITICAL(&stateMux);
  state.hasDht20Data = true;
  state.temperatureC = temperatureC;
  state.relativeHumidityPercent = humidityPercent;
  state.dht20DataReceivedAt = millis();
  portEXIT_CRITICAL(&stateMux);
  Serial.printf("DHT20: %.2f C, %.2f %% RH\n",
                temperatureC, humidityPercent);
}

void setRelay(bool enabled) {
  portENTER_CRITICAL(&stateMux);
  const bool changed = state.relayIsOn != enabled;
  state.relayIsOn = enabled;
  portEXIT_CRITICAL(&stateMux);
  if (!changed) {
    return;
  }
  digitalWrite(RELAY_PIN, enabled ? RELAY_ON_LEVEL : RELAY_OFF_LEVEL);
  Serial.printf("Relay %s\n", enabled ? "ON" : "OFF");
}

RuntimeState getStateSnapshot() {
  portENTER_CRITICAL(&stateMux);
  const RuntimeState snapshot = state;
  portEXIT_CRITICAL(&stateMux);
  return snapshot;
}

bool isRadarFresh(const RuntimeState& runtimeState, unsigned long now) {
  return runtimeState.hasRadarState &&
         now - runtimeState.lastRadarStateAt <= RADAR_STALE_TIMEOUT_MS;
}

bool isWithinAutomaticWindow(const RuntimeState& runtimeState,
                             const struct tm& localTime) {
  const uint16_t hour = static_cast<uint16_t>(localTime.tm_hour);
  if (runtimeState.autoStartHour < runtimeState.autoEndHour) {
    return hour >= runtimeState.autoStartHour &&
           hour < runtimeState.autoEndHour;
  }
  return hour >= runtimeState.autoStartHour ||
         hour < runtimeState.autoEndHour;
}

bool isAutomaticOffDelayActive(const RuntimeState& runtimeState,
                               unsigned long now) {
  return runtimeState.hasAutomaticOffTime &&
         now - runtimeState.automaticOffStartedAt <
             static_cast<unsigned long>(
                 runtimeState.automaticOnDurationMinutes) *
                 60000UL;
}

const char* lightModeName(LightMode mode) {
  switch (mode) {
    case LightMode::Off:
      return "off";
    case LightMode::On:
      return "on";
    case LightMode::Timed:
      return "timed";
    case LightMode::Auto:
      return "auto";
  }
  return "off";
}

void updateLight() {
  const unsigned long now = millis();
  bool timedModeExpired = false;
  portENTER_CRITICAL(&stateMux);
  if (state.lightMode == LightMode::Timed &&
      static_cast<int32_t>(now - state.timedDeadline) >= 0) {
    state.lightMode = LightMode::Auto;
    state.timedDeadline = 0;
    timedModeExpired = true;
  }
  const RuntimeState snapshot = state;
  portEXIT_CRITICAL(&stateMux);
  if (timedModeExpired) {
    Serial.println("Timed light mode expired; returning to auto.");
  }

  bool shouldBeOn = false;
  if (snapshot.lightMode == LightMode::On ||
      snapshot.lightMode == LightMode::Timed) {
    shouldBeOn = true;
  } else if (snapshot.lightMode == LightMode::Auto) {
    struct tm localTime = {};
    const bool clockValid = getSynchronizedLocalTime(&localTime);
    const bool withinWindow =
        clockValid && isWithinAutomaticWindow(snapshot, localTime);
    if (!withinWindow && snapshot.hasAutomaticOffTime) {
      portENTER_CRITICAL(&stateMux);
      state.hasAutomaticOffTime = false;
      portEXIT_CRITICAL(&stateMux);
    }
    shouldBeOn =
        withinWindow &&
        ((isRadarFresh(snapshot, now) && snapshot.radarPresenceDetected) ||
         isAutomaticOffDelayActive(snapshot, now));
  }
  setRelay(shouldBeOn);
}

bool persistLightMode(LightMode mode) {
  const LightMode modeToRestore =
      mode == LightMode::Timed ? LightMode::Off : mode;
  if (!settingsStorageReady) {
    return false;
  }
  if (persistedLightMode == modeToRestore) {
    return true;
  }
  const uint8_t value = static_cast<uint8_t>(modeToRestore);
  if (settingsStore.putUChar("lightMode", value) != sizeof(value)) {
    Serial.println("Could not persist light mode.");
    return false;
  }
  persistedLightMode = modeToRestore;
  return true;
}

void setLightMode(LightMode mode, uint16_t durationMinutes = 0) {
  portENTER_CRITICAL(&stateMux);
  state.lightMode = mode;
  state.timedDeadline =
      mode == LightMode::Timed
          ? millis() + static_cast<unsigned long>(durationMinutes) * 60000UL
          : 0;
  state.hasAutomaticOffTime = false;
  portEXIT_CRITICAL(&stateMux);
  Serial.printf("Light mode set to %s", lightModeName(mode));
  if (mode == LightMode::Timed) {
    Serial.printf(" for %u minutes", durationMinutes);
  }
  Serial.println(".");
}

void processRadarLine() {
  radarLine[radarLineLength] = '\0';
  char* line = radarLine;
  while (*line == ' ' || *line == '\t') {
    ++line;
  }
  size_t lineLength = std::strlen(line);
  while (lineLength > 0 &&
         (line[lineLength - 1] == ' ' || line[lineLength - 1] == '\t')) {
    line[--lineLength] = '\0';
  }

  if (std::strncmp(line, "Range ", 6) == 0) {
    char* end = nullptr;
    const long gate = std::strtol(line + 6, &end, 10);
    if (end != line + 6 && (*end == '\0' || *end == ' ')) {
      portENTER_CRITICAL(&stateMux);
      state.radarDistanceGate = static_cast<int>(gate);
      portEXIT_CRITICAL(&stateMux);
    }
  } else if (std::strcmp(line, "ON") == 0 ||
             std::strcmp(line, "PRESENT") == 0) {
    portENTER_CRITICAL(&stateMux);
    state.hasRadarState = true;
    state.radarPresenceDetected = true;
    state.lastRadarStateAt = millis();
    state.hasAutomaticOffTime = false;
    const int distanceGate = state.radarDistanceGate;
    portEXIT_CRITICAL(&stateMux);
    Serial.printf("Radar: presence detected");
    if (distanceGate >= 0) {
      Serial.printf(" (range gate %d)", distanceGate);
    }
    Serial.println();
    updateLight();
  } else if (std::strcmp(line, "OFF") == 0 ||
             std::strcmp(line, "ABSENT") == 0) {
    portENTER_CRITICAL(&stateMux);
    const bool presenceEnded = state.radarPresenceDetected;
    state.hasRadarState = true;
    state.radarPresenceDetected = false;
    state.lastRadarStateAt = millis();
    if (presenceEnded && state.lightMode == LightMode::Auto) {
      state.hasAutomaticOffTime = true;
      state.automaticOffStartedAt = state.lastRadarStateAt;
    }
    portEXIT_CRITICAL(&stateMux);
    Serial.println("Radar: no presence");
    updateLight();
  }

  radarLineLength = 0;
  radarLineOverflow = false;
}

void pollRadar() {
  while (radarSerial.available() > 0) {
    const char character = static_cast<char>(radarSerial.read());
    if (character == '\r' || character == '\n') {
      if (radarLineLength > 0 || radarLineOverflow) {
        if (radarLineOverflow) {
          Serial.println("Radar: input line exceeded buffer size.");
        } else {
          processRadarLine();
        }
      }
      continue;
    }
    if (radarLineOverflow) {
      continue;
    }
    if (radarLineLength + 1 >= RADAR_LINE_BUFFER_SIZE) {
      radarLineOverflow = true;
      radarLineLength = 0;
      continue;
    }
    radarLine[radarLineLength++] = character;
  }
}

bool createBasicAuthHeader() {
  if (std::strlen(ESP_API_USER) == 0 || std::strlen(ESP_API_PASSWORD) == 0 ||
      std::strstr(ESP_API_USER, "replace-with") != nullptr ||
      std::strstr(ESP_API_PASSWORD, "replace-with") != nullptr) {
    Serial.println("Set unique HomeNodes API credentials in secrets.h.");
    return false;
  }
  const String credentials =
      String(ESP_API_USER) + ":" + String(ESP_API_PASSWORD);
  unsigned char encoded[2 * MAX_AUTH_HEADER_LENGTH];
  size_t encodedLength = 0;
  const int result = mbedtls_base64_encode(
      encoded, sizeof(encoded), &encodedLength,
      reinterpret_cast<const unsigned char*>(credentials.c_str()),
      credentials.length());
  if (result != 0 || encodedLength + 7 >= MAX_AUTH_HEADER_LENGTH) {
    Serial.println("Radar light API credentials are invalid or too long.");
    return false;
  }
  encoded[encodedLength] = '\0';
  basicAuthHeader = "Basic ";
  basicAuthHeader += reinterpret_cast<const char*>(encoded);
  return true;
}

bool isAuthorized(httpd_req_t* request) {
  const size_t headerLength =
      httpd_req_get_hdr_value_len(request, "Authorization");
  if (headerLength == 0 || headerLength >= MAX_AUTH_HEADER_LENGTH) {
    return false;
  }

  char header[MAX_AUTH_HEADER_LENGTH];
  if (httpd_req_get_hdr_value_str(request, "Authorization", header,
                                  sizeof(header)) != ESP_OK ||
      basicAuthHeader.length() != headerLength) {
    return false;
  }
  uint8_t difference = 0;
  for (size_t i = 0; i < headerLength; ++i) {
    difference |= static_cast<uint8_t>(header[i] ^ basicAuthHeader.charAt(i));
  }
  return difference == 0;
}

bool requireAuthorization(httpd_req_t* request) {
  if (isAuthorized(request)) {
    return true;
  }
  httpd_resp_set_status(request, "401 Unauthorized");
  httpd_resp_set_hdr(request, "WWW-Authenticate",
                     "Basic realm=\"HomeNodes radar light\"");
  httpd_resp_set_type(request, "application/json");
  httpd_resp_set_hdr(request, "Cache-Control", "no-store");
  httpd_resp_sendstr(request, "{\"error\":\"unauthorized\"}");
  return false;
}

void sendJson(httpd_req_t* request, const char* status,
              JsonDocument& response) {
  String body;
  serializeJson(response, body);
  httpd_resp_set_status(request, status);
  httpd_resp_set_type(request, "application/json");
  httpd_resp_set_hdr(request, "Cache-Control", "no-store");
  httpd_resp_send(request, body.c_str(), body.length());
}

bool readJsonBody(httpd_req_t* request, JsonDocument& document) {
  if (request->content_len == 0 ||
      request->content_len > MAX_REQUEST_BODY_LENGTH) {
    return false;
  }
  char body[MAX_REQUEST_BODY_LENGTH + 1];
  size_t received = 0;
  while (received < request->content_len) {
    const int result = httpd_req_recv(
        request, body + received, request->content_len - received);
    if (result <= 0) {
      return false;
    }
    received += static_cast<size_t>(result);
  }
  body[received] = '\0';
  return deserializeJson(document, body, received) == DeserializationError::Ok &&
         document.is<JsonObject>();
}

void addAdvertisedMethod(JsonArray methods, const char* method,
                         const char* path) {
  JsonObject item = methods.add<JsonObject>();
  item["method"] = method;
  item["path"] = path;
}

void fillStatusResponse(JsonDocument& response) {
  const unsigned long now = millis();
  const RuntimeState snapshot = getStateSnapshot();
  const bool radarFresh = isRadarFresh(snapshot, now);
  const bool sensorFresh =
      snapshot.hasDht20Data &&
      now - snapshot.dht20DataReceivedAt <= MAX_SENSOR_DATA_AGE_MS;
  struct tm localTime = {};
  const bool clockValid = getSynchronizedLocalTime(&localTime);

  JsonObject client = response["client"].to<JsonObject>();
  client["clientId"] = CLIENT_ID;
  client["status"] =
      WiFi.status() == WL_CONNECTED && httpsServer != nullptr
          ? "active"
          : "error";
  client["statusReason"] =
      WiFi.status() != WL_CONNECTED
          ? "wifi_disconnected"
          : httpsServer == nullptr ? "https_api_unavailable" : "active";
  client["methods"].to<JsonArray>();
  JsonArray methods = client["methods"].as<JsonArray>();
  addAdvertisedMethod(methods, "GET", "/api/v1/status");
  addAdvertisedMethod(methods, "POST", "/api/v1/light");
  addAdvertisedMethod(methods, "POST", "/api/v1/settings");

  JsonObject clock = client["clock"].to<JsonObject>();
  clock["synchronized"] = clockValid;
  clock["timeZone"] = "Europe/Berlin";
  if (clockValid) {
    char formattedTime[24];
    std::strftime(formattedTime, sizeof(formattedTime), "%Y-%m-%dT%H:%M:%S",
                  &localTime);
    clock["localTime"] = formattedTime;
  } else {
    clock["localTime"] = nullptr;
  }

  JsonObject light = response["light"].to<JsonObject>();
  light["mode"] = lightModeName(snapshot.lightMode);
  light["relayStatus"] = snapshot.relayIsOn ? "on" : "off";
  light["motionDetected"] = radarFresh && snapshot.radarPresenceDetected;
  light["radarStatus"] = radarFresh ? "on" : "stale";
  JsonObject schedule = light["automaticWindow"].to<JsonObject>();
  schedule["startHour"] = snapshot.autoStartHour;
  schedule["endHour"] = snapshot.autoEndHour;
  schedule["timeZone"] = "Europe/Berlin";
  schedule["active"] =
      clockValid && isWithinAutomaticWindow(snapshot, localTime);
  light["automaticOnDurationMinutes"] =
      snapshot.automaticOnDurationMinutes;
  if (snapshot.lightMode == LightMode::Timed &&
      static_cast<int32_t>(snapshot.timedDeadline - now) > 0) {
    const unsigned long remainingMs = snapshot.timedDeadline - now;
    light["remainingMinutes"] =
        (remainingMs + 59999UL) / 60000UL;
  } else {
    light["remainingMinutes"] = 0;
  }

  JsonArray sensors = response["sensors"].to<JsonArray>();
  JsonObject radar = sensors.add<JsonObject>();
  radar["id"] = "presence-radar";
  radar["name"] = "Waveshare HMMD mmWave";
  radar["type"] = "mmWave";
  radar["status"] = radarFresh ? "on" : "off";
  radar["motionDetected"] =
      radarFresh ? snapshot.radarPresenceDetected : false;
  if (snapshot.radarDistanceGate >= 0) {
    radar["distanceGate"] = snapshot.radarDistanceGate;
  }
  JsonObject climate = sensors.add<JsonObject>();
  climate["id"] = "radar-light-climate";
  climate["name"] = "Temperatur und Luftfeuchtigkeit";
  climate["type"] = "DHT20";
  climate["status"] = sensorFresh ? "on" : "off";
  if (sensorFresh) {
    climate["temperatureC"] = snapshot.temperatureC;
    climate["relativeHumidityPercent"] = snapshot.relativeHumidityPercent;
  } else {
    climate["temperatureC"] = nullptr;
    climate["relativeHumidityPercent"] = nullptr;
  }

  JsonArray actuators = response["actuators"].to<JsonArray>();
  JsonObject relay = actuators.add<JsonObject>();
  relay["id"] = "radar-light-relay";
  relay["name"] = "Lichtrelais";
  relay["type"] = "relay";
  relay["status"] = snapshot.relayIsOn ? "on" : "off";
}

esp_err_t webUiHandler(httpd_req_t* request) {
  if (!requireAuthorization(request)) {
    return ESP_OK;
  }
  httpd_resp_set_type(request, "text/html; charset=utf-8");
  httpd_resp_set_hdr(request, "Cache-Control", "no-store");
  httpd_resp_sendstr(request, WEB_UI_HTML);
  return ESP_OK;
}

esp_err_t statusHandler(httpd_req_t* request) {
  if (!requireAuthorization(request)) {
    return ESP_OK;
  }
  JsonDocument response;
  fillStatusResponse(response);
  sendJson(request, "200 OK", response);
  return ESP_OK;
}

esp_err_t lightHandler(httpd_req_t* request) {
  if (!requireAuthorization(request)) {
    return ESP_OK;
  }
  JsonDocument document;
  if (!readJsonBody(request, document)) {
    httpd_resp_set_status(request, "400 Bad Request");
    httpd_resp_set_type(request, "application/json");
    httpd_resp_sendstr(request, "{\"error\":\"expected JSON object\"}");
    return ESP_OK;
  }

  JsonObjectConst body = document.as<JsonObjectConst>();
  const char* mode = body["mode"] | "";
  LightMode requestedMode = LightMode::Off;
  uint16_t duration = 0;
  if (std::strcmp(mode, "off") == 0 && body.size() == 1) {
    requestedMode = LightMode::Off;
  } else if (std::strcmp(mode, "on") == 0 && body.size() == 1) {
    requestedMode = LightMode::On;
  } else if (std::strcmp(mode, "auto") == 0 && body.size() == 1) {
    requestedMode = LightMode::Auto;
  } else if (std::strcmp(mode, "timed") == 0 && body.size() == 2 &&
             body["durationMinutes"].is<uint16_t>()) {
    duration = body["durationMinutes"].as<uint16_t>();
    if (duration < MIN_TIMED_MINUTES || duration > MAX_TIMED_MINUTES) {
      httpd_resp_set_status(request, "400 Bad Request");
      httpd_resp_set_type(request, "application/json");
      httpd_resp_sendstr(
          request, "{\"error\":\"durationMinutes must be from 1 to 1440\"}");
      return ESP_OK;
    }
    requestedMode = LightMode::Timed;
  } else {
    httpd_resp_set_status(request, "400 Bad Request");
    httpd_resp_set_type(request, "application/json");
    httpd_resp_sendstr(request, "{\"error\":\"unsupported light mode/body\"}");
    return ESP_OK;
  }

  if (!persistLightMode(requestedMode)) {
    httpd_resp_set_status(request, "503 Service Unavailable");
    httpd_resp_set_type(request, "application/json");
    httpd_resp_sendstr(
        request, "{\"error\":\"could_not_persist_light_mode\"}");
    return ESP_OK;
  }
  setLightMode(requestedMode, duration);

  JsonDocument response;
  fillStatusResponse(response);
  sendJson(request, "200 OK", response);
  return ESP_OK;
}

esp_err_t settingsHandler(httpd_req_t* request) {
  if (!requireAuthorization(request)) {
    return ESP_OK;
  }
  JsonDocument document;
  if (!readJsonBody(request, document)) {
    httpd_resp_set_status(request, "400 Bad Request");
    httpd_resp_set_type(request, "application/json");
    httpd_resp_sendstr(request, "{\"error\":\"expected JSON object\"}");
    return ESP_OK;
  }

  JsonObjectConst body = document.as<JsonObjectConst>();
  if (body.size() == 1 && body["automaticOnDurationMinutes"].is<uint16_t>()) {
    const uint16_t duration =
        body["automaticOnDurationMinutes"].as<uint16_t>();
    if (duration < MIN_TIMED_MINUTES || duration > MAX_TIMED_MINUTES) {
      httpd_resp_set_status(request, "400 Bad Request");
      httpd_resp_set_type(request, "application/json");
      httpd_resp_sendstr(
          request,
          "{\"error\":\"automaticOnDurationMinutes must be from 1 to 1440\"}");
      return ESP_OK;
    }
    const RuntimeState snapshot = getStateSnapshot();
    if (!settingsStorageReady ||
        (snapshot.automaticOnDurationMinutes != duration &&
         settingsStore.putUShort("autoOnMins", duration) != sizeof(duration))) {
      httpd_resp_set_status(request, "503 Service Unavailable");
      httpd_resp_set_type(request, "application/json");
      httpd_resp_sendstr(
          request, "{\"error\":\"could_not_persist_auto_on_duration\"}");
      return ESP_OK;
    }
    portENTER_CRITICAL(&stateMux);
    state.automaticOnDurationMinutes = duration;
    portEXIT_CRITICAL(&stateMux);
    Serial.printf("Automatic light on-duration set to %u minutes.\n",
                  duration);
    JsonDocument response;
    fillStatusResponse(response);
    sendJson(request, "200 OK", response);
    return ESP_OK;
  } else if (body.size() != 2 || !body["autoStartHour"].is<uint16_t>() ||
             !body["autoEndHour"].is<uint16_t>()) {
    httpd_resp_set_status(request, "400 Bad Request");
    httpd_resp_set_type(request, "application/json");
    httpd_resp_sendstr(
        request,
        "{\"error\":\"provide automaticOnDurationMinutes (1-1440) or autoStartHour and autoEndHour\"}");
    return ESP_OK;
  }

  const uint16_t startHour = body["autoStartHour"].as<uint16_t>();
  const uint16_t endHour = body["autoEndHour"].as<uint16_t>();
  if (startHour > 23 || endHour > 23 || startHour == endHour) {
    httpd_resp_set_status(request, "400 Bad Request");
    httpd_resp_set_type(request, "application/json");
    httpd_resp_sendstr(
        request,
        "{\"error\":\"hours must be 0..23 and start must differ from end\"}");
    return ESP_OK;
  }
  const uint32_t packedWindow =
      (static_cast<uint32_t>(startHour) << 8) | endHour;
  const RuntimeState snapshot = getStateSnapshot();
  if (!settingsStorageReady ||
      ((snapshot.autoStartHour != startHour ||
        snapshot.autoEndHour != endHour) &&
       settingsStore.putUInt("window", packedWindow) != sizeof(packedWindow))) {
    httpd_resp_set_status(request, "503 Service Unavailable");
    httpd_resp_set_type(request, "application/json");
    httpd_resp_sendstr(request, "{\"error\":\"could not persist schedule\"}");
    return ESP_OK;
  }

  portENTER_CRITICAL(&stateMux);
  state.autoStartHour = startHour;
  state.autoEndHour = endHour;
  portEXIT_CRITICAL(&stateMux);
  Serial.printf("Automatic light window set to %02u:00-%02u:00.\n",
                startHour, endHour);
  JsonDocument response;
  fillStatusResponse(response);
  sendJson(request, "200 OK", response);
  return ESP_OK;
}

bool startHttpsServer() {
  if (std::strstr(ESP_SERVER_CERTIFICATE_PEM, "replace with") != nullptr ||
      std::strstr(ESP_SERVER_PRIVATE_KEY_PEM, "replace with") != nullptr) {
    Serial.println("HTTPS server certificate/key are not configured.");
    return false;
  }
  httpd_ssl_config_t config = HTTPD_SSL_CONFIG_DEFAULT();
  config.cacert_pem =
      reinterpret_cast<const uint8_t*>(ESP_SERVER_CERTIFICATE_PEM);
  config.cacert_len = std::strlen(ESP_SERVER_CERTIFICATE_PEM) + 1;
  config.prvtkey_pem =
      reinterpret_cast<const uint8_t*>(ESP_SERVER_PRIVATE_KEY_PEM);
  config.prvtkey_len = std::strlen(ESP_SERVER_PRIVATE_KEY_PEM) + 1;
  config.port_secure = 443;
  config.httpd.max_uri_handlers = 4;
  config.httpd.recv_wait_timeout = HTTP_TIMEOUT_MS / 1000;
  config.httpd.send_wait_timeout = HTTP_TIMEOUT_MS / 1000;

  if (httpd_ssl_start(&httpsServer, &config) != ESP_OK) {
    Serial.println("Could not start ESP32 HTTPS API server.");
    httpsServer = nullptr;
    return false;
  }

  const httpd_uri_t webUiUri = {"/", HTTP_GET, webUiHandler, nullptr};
  const httpd_uri_t statusUri = {
      "/api/v1/status", HTTP_GET, statusHandler, nullptr};
  const httpd_uri_t lightUri = {
      "/api/v1/light", HTTP_POST, lightHandler, nullptr};
  const httpd_uri_t settingsUri = {
      "/api/v1/settings", HTTP_POST, settingsHandler, nullptr};
  if (httpd_register_uri_handler(httpsServer, &webUiUri) != ESP_OK ||
      httpd_register_uri_handler(httpsServer, &statusUri) != ESP_OK ||
      httpd_register_uri_handler(httpsServer, &lightUri) != ESP_OK ||
      httpd_register_uri_handler(httpsServer, &settingsUri) != ESP_OK) {
    Serial.println("Could not register ESP32 HTTPS API routes.");
    httpd_ssl_stop(httpsServer);
    httpsServer = nullptr;
    return false;
  }
  Serial.println("ESP32 radar light HTTPS API listening on port 443.");
  return true;
}

void stopNetworkServices() {
  if (httpsServer != nullptr) {
    httpd_ssl_stop(httpsServer);
    httpsServer = nullptr;
  }
  if (mdnsStarted) {
    MDNS.end();
    mdnsStarted = false;
  }
}

void startNetworkServices() {
  configTzTime(TIME_ZONE, NTP_SERVER);
  if (MDNS.begin(CLIENT_ID)) {
    mdnsStarted = true;
    MDNS.addService("https", "tcp", 443);
    Serial.printf("mDNS hostname: %s.local\n", CLIENT_ID);
  } else {
    Serial.println("Could not start mDNS discovery.");
  }
  if (!createBasicAuthHeader() || !startHttpsServer()) {
    Serial.println("Radar light API is unavailable.");
  }
}

void loadSettings() {
  settingsStorageReady = settingsStore.begin(SETTINGS_NAMESPACE, false);
  if (!settingsStorageReady) {
    Serial.println("Could not open NVS; default schedule will be used.");
    return;
  }
  const uint8_t storedMode =
      settingsStore.getUChar("lightMode",
                             static_cast<uint8_t>(LightMode::Off));
  if (storedMode <= static_cast<uint8_t>(LightMode::Auto)) {
    persistedLightMode = static_cast<LightMode>(storedMode);
    state.lightMode = persistedLightMode;
  } else {
    Serial.println("Stored light mode is invalid; using OFF.");
    const uint8_t offMode = static_cast<uint8_t>(LightMode::Off);
    if (settingsStore.putUChar("lightMode", offMode) != sizeof(offMode)) {
      Serial.println("Could not restore the default light mode in NVS.");
    }
    persistedLightMode = LightMode::Off;
    state.lightMode = LightMode::Off;
  }

  const uint32_t packedWindow = settingsStore.getUInt("window", (6U << 8) | 22U);
  state.autoStartHour = (packedWindow >> 8) & 0xFF;
  state.autoEndHour = packedWindow & 0xFF;
  if (state.autoStartHour > 23 || state.autoEndHour > 23 ||
      state.autoStartHour == state.autoEndHour) {
    state.autoStartHour = 6;
    state.autoEndHour = 22;
    Serial.println("Stored schedule is invalid; using 06:00-22:00.");
  }
  state.automaticOnDurationMinutes = settingsStore.getUShort("autoOnMins", 1);
  if (state.automaticOnDurationMinutes < MIN_TIMED_MINUTES ||
      state.automaticOnDurationMinutes > MAX_TIMED_MINUTES) {
    state.automaticOnDurationMinutes = 1;
    Serial.println("Stored automatic on-duration is invalid; using 1 minute.");
    if (settingsStore.putUShort("autoOnMins", 1) != sizeof(uint16_t)) {
      Serial.println("Could not restore the default automatic on-duration.");
    }
  }
}

}  // namespace

void setup() {
  digitalWrite(RELAY_PIN, RELAY_OFF_LEVEL);
  pinMode(RELAY_PIN, OUTPUT);

  Serial.begin(115200);
  delay(200);
  Serial.println();
  Serial.println("PWM is disabled; the M281 is controlled as an on/off output.");

  loadSettings();
  Serial.printf("HomeNodes ESP32 radar light starting in mode %s.\n",
                lightModeName(state.lightMode));
  Serial.printf("Automatic window: %02u:00-%02u:00 Europe/Berlin.\n",
                state.autoStartHour, state.autoEndHour);
  Serial.printf("Automatic on-duration: %u minutes.\n",
                state.automaticOnDurationMinutes);

  Wire.begin(DHT20_SDA_PIN, DHT20_SCL_PIN);
  Serial.printf("DHT20 I2C pins: SDA GPIO %u, SCL GPIO %u.\n",
                DHT20_SDA_PIN, DHT20_SCL_PIN);
  pollDht20();
  lastSensorPollAt = millis();

  radarSerial.begin(
      RADAR_BAUD_RATE, SERIAL_8N1, RADAR_RX_PIN, RADAR_TX_PIN);
  Serial.printf("HMMD UART: RX GPIO %u, TX GPIO %u, %lu baud.\n",
                RADAR_RX_PIN, RADAR_TX_PIN,
                static_cast<unsigned long>(RADAR_BAUD_RATE));

  WiFi.mode(WIFI_STA);
  WiFi.setHostname(CLIENT_ID);
  WiFi.setAutoReconnect(true);
  WiFi.begin(WIFI_SSID, WIFI_PASSWORD);
  Serial.printf("Connecting to Wi-Fi for %s...\n", CLIENT_ID);
}

void loop() {
  pollRadar();
  const unsigned long now = millis();
  if (now - lastSensorPollAt >= SENSOR_POLL_INTERVAL_MS) {
    lastSensorPollAt = now;
    pollDht20();
  }

  const bool wifiConnected = WiFi.status() == WL_CONNECTED;
  if (!wifiConnected) {
    if (wasWiFiConnected) {
      stopNetworkServices();
      Serial.println("Wi-Fi disconnected; local light control continues.");
    }
    wasWiFiConnected = false;
    if (now - lastWiFiRetryAt >= WIFI_RETRY_INTERVAL_MS) {
      lastWiFiRetryAt = now;
      WiFi.reconnect();
    }
  } else if (!wasWiFiConnected) {
    wasWiFiConnected = true;
    Serial.printf("Wi-Fi connected: %s\n", WiFi.localIP().toString().c_str());
    startNetworkServices();
  }

  updateLight();
  delay(2);
}
