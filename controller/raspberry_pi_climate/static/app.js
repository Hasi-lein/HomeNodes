const clientListElement = document.querySelector("#client-list");
const refreshClientsButton = document.querySelector("#refresh-clients");
const chartWidgets = [];
let latestClimateReading = null;
const colors = {
  temperature: "#d56443",
  humidity: "#3185a3",
  battery: "#a07824",
  grid: "#e9eeeb",
  text: "#7b8981",
};

const propertyLabels = {
  actuators: "Aktoren",
  apiLoggingEnabled: "API-Protokollierung",
  battery: "Batterie",
  batteryVoltageV: "Akku-Spannung",
  camera: "Kamera",
  cameraReady: "Kamera bereit",
  captureServiceReady: "Aufnahmedienst bereit",
  captureState: "Aufnahmestatus",
  client: "Client",
  clientId: "Client-ID",
  clock: "Uhr",
  controlReason: "Regelungsgrund",
  controlReasonLabel: "Regelungsgrund",
  enabled: "Freigabe",
  heaterEnabled: "Heizungsfreigabe",
  humidityPercent: "Luftfeuchtigkeit",
  id: "ID",
  imagesPerBatch: "Bilder je Serie",
  imagesUploadedInBatch: "Hochgeladene Bilder dieser Serie",
  lastError: "Letzter Fehler",
  lastSuccessAt: "Letzter erfolgreicher Kontakt",
  light: "Licht",
  logEnabled: "Protokollierung aktiv",
  logStorageStatus: "Protokollspeicher",
  methods: "Methoden",
  mode: "Modus",
  motionDetected: "Bewegung erkannt",
  name: "Name",
  relativeHumidityPercent: "Luftfeuchtigkeit",
  relayStatus: "Relais",
  sensors: "Sensoren",
  status: "Status",
  statusReason: "Statusgrund",
  temperatureC: "Temperatur",
  temperatureControl: "Temperaturregelung",
  targetTemperatureC: "Solltemperatur",
  timeZone: "Zeitzone",
  totalImagesUploaded: "Insgesamt hochgeladene Bilder",
  type: "Typ",
  voltageV: "Spannung",
};

function formatTime(value) {
  return new Date(value).toLocaleString("de-DE", {
    day: "2-digit",
    month: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
  });
}

async function loadStatus() {
  try {
    const response = await fetch("/api/v1/status", { cache: "no-store" });
    if (!response.ok) {
      throw new Error(`Status HTTP ${response.status}`);
    }
    const data = await response.json();
    if (data.reading) {
      latestClimateReading = data.reading;
    }
    updateClimateReadingCards();
  } catch (error) {
    const sampleTimeElement = document.querySelector("#room-sample-time");
    if (sampleTimeElement) {
      sampleTimeElement.textContent =
        `Messwerte konnten nicht geladen werden: ${error.message}`;
      sampleTimeElement.classList.add("is-error");
    }
  }
}

function updateClimateReadingCards() {
  const temperature = document.querySelector("#room-temperature");
  if (!temperature) {
    return;
  }
  const humidity = document.querySelector("#room-humidity");
  const battery = document.querySelector("#room-battery-voltage");
  const sampleTime = document.querySelector("#room-sample-time");
  if (latestClimateReading) {
    temperature.textContent =
      `${latestClimateReading.temperatureC.toFixed(1)} °C`;
    humidity.textContent =
      `${latestClimateReading.humidityPercent.toFixed(1)} %`;
    battery.textContent = Number.isFinite(latestClimateReading.batteryVoltageV)
      ? `${latestClimateReading.batteryVoltageV.toFixed(2)} V`
      : "—";
    sampleTime.textContent =
      `Letzte Messung: ${formatTime(latestClimateReading.sampledAt)}`;
    sampleTime.classList.remove("is-error");
  }
}

function propertyLabel(key) {
  return propertyLabels[key] || key;
}

function propertyValue(value) {
  if (value === null || value === undefined || value === "") {
    return "—";
  }
  if (typeof value === "boolean") {
    return value ? "Ja" : "Nein";
  }
  if (typeof value === "number") {
    return Number.isInteger(value) ? String(value) : value.toFixed(2);
  }
  return String(value);
}

function createPropertyList(values) {
  const list = document.createElement("dl");
  list.className = "property-list";
  for (const [key, value] of Object.entries(values)) {
    const item = document.createElement("div");
    item.className = "property-item";
    const term = document.createElement("dt");
    term.textContent = propertyLabel(key);
    const detail = document.createElement("dd");
    if (Array.isArray(value)) {
      if (value.length === 0) {
        detail.textContent = "—";
      } else {
        const nested = document.createElement("div");
        nested.className = "property-array";
        value.forEach((entry, index) => {
          const entryElement = document.createElement("section");
          entryElement.className = "property-array-item";
          const heading = document.createElement("h4");
          heading.textContent = `${propertyLabel(key)} ${index + 1}`;
          entryElement.append(heading);
          if (entry && typeof entry === "object") {
            entryElement.append(createPropertyList(entry));
          } else {
            const text = document.createElement("span");
            text.textContent = propertyValue(entry);
            entryElement.append(text);
          }
          nested.append(entryElement);
        });
        detail.append(nested);
      }
    } else if (value && typeof value === "object") {
      detail.append(createPropertyList(value));
    } else {
      detail.textContent = propertyValue(value);
    }
    item.append(term, detail);
    list.append(item);
  }
  return list;
}

function clientStatusLabel(status) {
  return {
    active: "Aktiv",
    error: "Fehler",
    waiting: "Wartet",
    discovered: "Entdeckt · nicht eingerichtet",
  }[status] || status || "Unbekannt";
}

async function invokeClientMethod(client, method, path, body, message, button) {
  const buttons = button ? [button] : [];
  buttons.forEach((item) => { item.disabled = true; });
  message.textContent = "Sende Anfrage …";
  message.classList.remove("is-error");
  try {
    const response = await fetch(`/api/v1/clients/${encodeURIComponent(client.id)}/method`, {
      method: "POST",
      headers: { "Content-Type": "application/json", Accept: "application/json" },
      body: JSON.stringify({ method, path, body }),
    });
    const result = await response.json();
    if (!response.ok) {
      throw new Error(result.error || `HTTP ${response.status}`);
    }
    const successMessage =
      path === "/api/v1/camera/capture"
        ? "Drei Bilder wurden zur Aufnahme angenommen."
        : "Änderung erfolgreich an den Client gesendet.";
    await Promise.all([loadClients(), loadStatus()]);
    const updatedCard = document.getElementById(`client-${client.id}`);
    const updatedMessage = updatedCard
      ? updatedCard.querySelector(".client-action-message")
      : null;
    if (updatedMessage) {
      updatedMessage.textContent = successMessage;
    }
  } catch (error) {
    message.textContent = `Anfrage fehlgeschlagen: ${error.message}`;
    message.classList.add("is-error");
  } finally {
    buttons.forEach((item) => { item.disabled = false; });
  }
}

function addMethodButton(container, client, method, path, body, label, message) {
  const button = document.createElement("button");
  button.type = "button";
  button.className = "action-button";
  button.textContent = label;
  button.addEventListener("click", () => {
    invokeClientMethod(client, method, path, body, message, button);
  });
  container.append(button);
}

function addSettingForm(container, client, key, initialValue, message) {
  const form = document.createElement("form");
  form.className = "client-setting-form";
  const label = document.createElement("label");
  label.textContent = propertyLabel(key);
  let input;
  if (key === "targetTemperatureC") {
    input = document.createElement("input");
    input.type = "number";
    input.min = "5";
    input.max = "35";
    input.step = "0.5";
    input.required = true;
    input.inputMode = "decimal";
    input.value = Number.isFinite(initialValue) ? initialValue : 21;
  } else {
    input = document.createElement("select");
    for (const value of [true, false]) {
      const option = document.createElement("option");
      option.value = String(value);
      option.textContent = value ? "Aktiviert" : "Deaktiviert";
      input.append(option);
    }
    input.value = String(initialValue === true);
  }
  label.append(input);
  const button = document.createElement("button");
  button.type = "submit";
  button.className = "action-button";
  button.textContent = "Speichern";
  form.append(label, button);
  form.addEventListener("submit", (event) => {
    event.preventDefault();
    const value = key === "targetTemperatureC" ? Number(input.value) : input.value === "true";
    if (key === "targetTemperatureC" &&
        (!Number.isFinite(value) || value < 5 || value > 35)) {
      message.textContent = "Solltemperatur muss zwischen 5 und 35 °C liegen.";
      message.classList.add("is-error");
      return;
    }
    invokeClientMethod(
      client,
      "POST",
      "/api/v1/settings",
      { [key]: value },
      message,
      button,
    );
  });
  container.append(form);
}

function addLightControls(
  container,
  client,
  message,
  { timedMode = "on", maxDuration = 60 } = {},
) {
  const form = document.createElement("form");
  form.className = "client-setting-form";
  const label = document.createElement("label");
  label.textContent = "Lichtmodus";
  const mode = document.createElement("select");
  for (const [value, text] of [
    ["auto", "Automatik"],
    ["off", "Aus"],
    [timedMode, "Zeitbegrenzt ein"],
  ]) {
    const option = document.createElement("option");
    option.value = value;
    option.textContent = text;
    mode.append(option);
  }
  const currentMode = client.data && client.data.light
    ? client.data.light.mode
    : "off";
  mode.value = ["auto", "off", timedMode].includes(currentMode)
    ? currentMode
    : "off";
  label.append(mode);
  const durationLabel = document.createElement("label");
  durationLabel.textContent = "Dauer (Minuten)";
  const duration = document.createElement("input");
  duration.type = "number";
  duration.min = "1";
  duration.max = String(maxDuration);
  duration.value = "15";
  duration.required = true;
  durationLabel.append(duration);
  const button = document.createElement("button");
  button.type = "submit";
  button.className = "action-button";
  button.textContent = "Lichtmodus setzen";
  form.append(label, durationLabel, button);
  const updateDurationVisibility = () => {
    durationLabel.hidden = mode.value !== timedMode;
  };
  mode.addEventListener("change", updateDurationVisibility);
  updateDurationVisibility();
  form.addEventListener("submit", (event) => {
    event.preventDefault();
    const body = mode.value === timedMode
      ? { mode: timedMode, durationMinutes: Number(duration.value) }
      : { mode: mode.value };
    if (body.mode === timedMode &&
        (!Number.isInteger(body.durationMinutes) ||
          body.durationMinutes < 1 || body.durationMinutes > maxDuration)) {
      message.textContent = `Dauer muss zwischen 1 und ${maxDuration} Minuten liegen.`;
      message.classList.add("is-error");
      return;
    }
    invokeClientMethod(client, "POST", "/api/v1/light", body, message, button);
  });
  container.append(form);
}

function addAutomaticLightSettingsForms(container, client, light, message) {
  const window = light.automaticWindow;
  if (!window) {
    return;
  }

  const windowForm = document.createElement("form");
  windowForm.className = "client-setting-form";
  const windowInputs = {};
  for (const [key, labelText, value] of [
    ["autoStartHour", "Auto ab Stunde", window.startHour],
    ["autoEndHour", "Auto bis Stunde", window.endHour],
  ]) {
    const label = document.createElement("label");
    label.textContent = labelText;
    const input = document.createElement("input");
    input.type = "number";
    input.min = "0";
    input.max = "23";
    input.step = "1";
    input.required = true;
    input.value = Number.isInteger(value) ? String(value) : "";
    label.append(input);
    windowForm.append(label);
    windowInputs[key] = input;
  }
  const saveWindow = document.createElement("button");
  saveWindow.type = "submit";
  saveWindow.className = "action-button";
  saveWindow.textContent = "Zeitfenster speichern";
  windowForm.append(saveWindow);
  windowForm.addEventListener("submit", (event) => {
    event.preventDefault();
    const start = Number(windowInputs.autoStartHour.value);
    const end = Number(windowInputs.autoEndHour.value);
    if (!Number.isInteger(start) || !Number.isInteger(end) ||
        start < 0 || start > 23 || end < 0 || end > 23 || start === end) {
      message.textContent = "Stunden müssen verschieden und zwischen 0 und 23 liegen.";
      message.classList.add("is-error");
      return;
    }
    invokeClientMethod(
      client,
      "POST",
      "/api/v1/settings",
      { autoStartHour: start, autoEndHour: end },
      message,
      saveWindow,
    );
  });
  container.append(windowForm);

  const durationForm = document.createElement("form");
  durationForm.className = "client-setting-form";
  const label = document.createElement("label");
  label.textContent = "Auto-Nachlaufzeit (Minuten)";
  const duration = document.createElement("input");
  duration.type = "number";
  duration.min = "1";
  duration.max = "1440";
  duration.step = "1";
  duration.required = true;
  duration.value = Number.isInteger(light.automaticOnDurationMinutes)
    ? String(light.automaticOnDurationMinutes)
    : "1";
  label.append(duration);
  const saveDuration = document.createElement("button");
  saveDuration.type = "submit";
  saveDuration.className = "action-button";
  saveDuration.textContent = "Nachlaufzeit speichern";
  durationForm.append(label, saveDuration);
  durationForm.addEventListener("submit", (event) => {
    event.preventDefault();
    const minutes = Number(duration.value);
    if (!Number.isInteger(minutes) || minutes < 1 || minutes > 1440) {
      message.textContent = "Nachlaufzeit muss zwischen 1 und 1440 Minuten liegen.";
      message.classList.add("is-error");
      return;
    }
    invokeClientMethod(
      client,
      "POST",
      "/api/v1/settings",
      { automaticOnDurationMinutes: minutes },
      message,
      saveDuration,
    );
  });
  container.append(durationForm);
}

function addClientChart(container, clientId, title, keys) {
  const section = document.createElement("section");
  section.className = "chart-card client-chart-card";
  const heading = document.createElement("div");
  heading.className = "chart-heading";
  const titleGroup = document.createElement("div");
  const eyebrow = document.createElement("p");
  eyebrow.className = "eyebrow";
  eyebrow.textContent = "MESSVERLAUF";
  const headingText = document.createElement("h3");
  headingText.textContent = title;
  titleGroup.append(eyebrow, headingText);
  const rangeLabel = document.createElement("label");
  rangeLabel.textContent = "Zeitraum";
  const range = document.createElement("select");
  range.setAttribute("aria-label", `${title}: Zeitraum`);
  for (const [value, text] of [
    ["1", "Letzte Stunde"],
    ["6", "Letzte 6 Stunden"],
    ["24", "Letzte 24 Stunden"],
    ["168", "Letzte 7 Tage"],
    ["720", "Letzte 30 Tage"],
  ]) {
    const option = document.createElement("option");
    option.value = value;
    option.textContent = text;
    option.selected = value === "24";
    range.append(option);
  }
  rangeLabel.append(range);
  heading.append(titleGroup, rangeLabel);

  const legend = document.createElement("div");
  legend.className = "legend";
  const labels = {
    temperatureC: ["temperature-dot", "Temperatur (°C)"],
    humidityPercent: ["humidity-dot", "Luftfeuchtigkeit (%)"],
    batteryVoltageV: ["battery-dot", "Akku-Spannung (V)"],
  };
  for (const key of keys) {
    const [dotClass, label] = labels[key];
    const item = document.createElement("span");
    const dot = document.createElement("i");
    dot.className = `legend-dot ${dotClass}`;
    item.append(dot, document.createTextNode(label));
    legend.append(item);
  }

  const chartWrap = document.createElement("div");
  chartWrap.className = "chart-wrap";
  const canvas = document.createElement("canvas");
  canvas.setAttribute("aria-label", `Grafik von ${title}`);
  const tooltip = document.createElement("div");
  tooltip.className = "chart-tooltip";
  tooltip.setAttribute("role", "status");
  tooltip.hidden = true;
  chartWrap.append(canvas, tooltip);
  const message = document.createElement("p");
  message.className = "chart-message";
  message.setAttribute("aria-live", "polite");
  section.append(heading, legend, chartWrap, message);

  const widget = {
    clientId,
    keys,
    rangeElement: range,
    canvas,
    tooltipElement: tooltip,
    messageElement: message,
    points: [],
    geometry: null,
  };
  canvas.addEventListener("pointermove", (event) => updateTooltip(widget, event));
  canvas.addEventListener("pointerleave", () => {
    tooltip.hidden = true;
    drawChart(widget);
  });
  range.addEventListener("change", () => loadGraph(widget));
  chartWidgets.push(widget);
  container.append(section);
  return widget;
}

function addClimateReadings(container, client) {
  const sensors = client.data && Array.isArray(client.data.sensors)
    ? client.data.sensors
    : [];
  const climateSensor = sensors.find((item) => item.id === "room-climate") ||
    sensors.find((item) => item.type === "DHT20");
  const batterySensor = sensors.find((item) => item.id === "battery-voltage") ||
    sensors.find((item) => item.type === "battery");
  const section = document.createElement("section");
  section.className = "client-readings";
  const heading = document.createElement("h3");
  heading.textContent = "Aktuelle Messwerte";
  const cards = document.createElement("div");
  cards.className = "readings";
  for (const [label, value, unit, cardClass, id] of [
    [
      "Temperatur",
      climateSensor && climateSensor.temperatureC,
      "°C",
      "temperature-card",
      "room-temperature",
    ],
    [
      "Luftfeuchtigkeit",
      climateSensor && climateSensor.relativeHumidityPercent,
      "%",
      "humidity-card",
      "room-humidity",
    ],
    [
      "Akku-Spannung",
      batterySensor && batterySensor.voltageV,
      "V",
      "battery-card",
      "room-battery-voltage",
    ],
  ]) {
    const card = document.createElement("article");
    card.className = `reading-card ${cardClass}`;
    const readingLabel = document.createElement("span");
    readingLabel.className = "reading-label";
    readingLabel.textContent = label;
    const readingValue = document.createElement("strong");
    readingValue.id = id;
    readingValue.className = "reading-value";
    readingValue.textContent = Number.isFinite(value)
      ? `${value.toFixed(label === "Akku-Spannung" ? 2 : 1)} ${unit}`
      : "—";
    const readingTime = document.createElement("span");
    readingTime.className = "reading-time";
    readingTime.textContent = climateSensor && climateSensor.status === "on"
      ? "Aktueller Sensorwert"
      : "Warte auf Sensor";
    card.append(readingLabel, readingValue, readingTime);
    cards.append(card);
  }
  const sampleTime = document.createElement("p");
  sampleTime.id = "room-sample-time";
  sampleTime.className = "reading-time";
  sampleTime.textContent = latestClimateReading
    ? `Letzte Messung: ${formatTime(latestClimateReading.sampledAt)}`
    : climateSensor && climateSensor.status === "on"
      ? "Aktueller ESP32-Wert · wartet auf Archivierung"
      : "Warte auf erste Messung";
  section.append(heading, cards, sampleTime);
  container.append(section);
  updateClimateReadingCards();
}

function addCameraReadings(container, client) {
  const sensor = (client.data && Array.isArray(client.data.sensors)
    ? client.data.sensors
    : []
  ).find((item) => item.type === "DHT20");
  const readings = document.createElement("section");
  readings.className = "client-readings";
  const heading = document.createElement("h3");
  heading.textContent = "Aktuelle Messwerte";
  const cards = document.createElement("div");
  cards.className = "readings";
  for (const [label, value, unit, cardClass] of [
    ["Temperatur", sensor && sensor.temperatureC, "°C", "temperature-card"],
    [
      "Luftfeuchtigkeit",
      sensor && sensor.relativeHumidityPercent,
      "%",
      "humidity-card",
    ],
  ]) {
    const card = document.createElement("article");
    card.className = `reading-card ${cardClass}`;
    const readingLabel = document.createElement("span");
    readingLabel.className = "reading-label";
    readingLabel.textContent = label;
    const readingValue = document.createElement("strong");
    readingValue.className = "reading-value";
    readingValue.textContent = Number.isFinite(value)
      ? `${value.toFixed(1)} ${unit}`
      : "—";
    const readingTime = document.createElement("span");
    readingTime.className = "reading-time";
    readingTime.textContent = sensor && sensor.status === "on"
      ? "Aktueller Sensorwert"
      : "Warte auf Sensor";
    card.append(readingLabel, readingValue, readingTime);
    cards.append(card);
  }
  readings.append(heading, cards);
  container.append(readings);
}

async function loadCameraGallery(gallery, feedback = null) {
  feedback = feedback || gallery.parentElement.querySelector(
    ".camera-gallery-feedback",
  );
  gallery.textContent = "Bilder werden geladen …";
  try {
    const response = await fetch("/api/v1/camera/images?limit=24", { cache: "no-store" });
    const data = await response.json();
    if (!response.ok) {
      throw new Error(data.error || `HTTP ${response.status}`);
    }
    gallery.replaceChildren();
    if (data.images.length === 0) {
      gallery.textContent = "Noch keine Bilder gespeichert.";
      return;
    }
    if (feedback && !feedback.textContent && !data.images[0].recognitionAvailable) {
      feedback.textContent = "YOLO wird nach Aktivierung auf geeigneter Hardware verfügbar.";
    }
    for (const image of data.images) {
      const card = document.createElement("article");
      card.className = "camera-image-card";
      const link = document.createElement("a");
      link.className = "camera-image";
      link.href = image.url;
      link.target = "_blank";
      link.rel = "noreferrer";
      const thumbnail = document.createElement("img");
      thumbnail.src = image.url;
      thumbnail.alt = `Terrassenaufnahme ${formatTime(image.modifiedAt)}`;
      thumbnail.loading = "lazy";
      const caption = document.createElement("span");
      caption.textContent = formatTime(image.modifiedAt);
      link.append(thumbnail, caption);
      if (image.recognizedPatterns.length > 0) {
        const patterns = document.createElement("span");
        patterns.className = "camera-image-patterns";
        patterns.textContent = image.recognizedPatterns.join(", ");
        link.append(patterns);
      }
      const actions = document.createElement("div");
      actions.className = "camera-image-actions";
      const deleteButton = document.createElement("button");
      deleteButton.type = "button";
      deleteButton.className = "camera-image-delete";
      deleteButton.setAttribute("aria-label", "Bild löschen");
      deleteButton.title = "Bild löschen";
      const icon = document.createElementNS("http://www.w3.org/2000/svg", "svg");
      icon.setAttribute("viewBox", "0 0 24 24");
      icon.setAttribute("aria-hidden", "true");
      icon.setAttribute("focusable", "false");
      const iconPath = document.createElementNS(
        "http://www.w3.org/2000/svg",
        "path",
      );
      iconPath.setAttribute(
        "d",
        "M4 7h16M10 11v6m4-6v6M5 7l1 14h12l1-14M9 7V4h6v3",
      );
      icon.append(iconPath);
      deleteButton.append(icon);
      deleteButton.addEventListener("click", () => {
        deleteCameraImage(gallery, image.filename, deleteButton);
      });
      const recognizeButton = document.createElement("button");
      recognizeButton.type = "button";
      recognizeButton.className = "camera-image-recognize";
      recognizeButton.setAttribute("aria-label", "Mustererkennung mit YOLO starten");
      recognizeButton.title = image.recognitionAvailable
        ? "Mustererkennung mit YOLO starten"
        : "YOLO ist auf diesem Host noch nicht aktiviert";
      recognizeButton.disabled = image.recognitionAvailable !== true;
      const recognizeIcon = document.createElementNS(
        "http://www.w3.org/2000/svg",
        "svg",
      );
      recognizeIcon.setAttribute("viewBox", "0 0 24 24");
      recognizeIcon.setAttribute("aria-hidden", "true");
      recognizeIcon.setAttribute("focusable", "false");
      const recognizePath = document.createElementNS(
        "http://www.w3.org/2000/svg",
        "path",
      );
      recognizePath.setAttribute(
        "d",
        "M4 4h6v6H4zM14 4h6v6h-6zM4 14h6v6H4zM14 14h6v6h-6z",
      );
      recognizeIcon.append(recognizePath);
      recognizeButton.append(recognizeIcon);
      recognizeButton.addEventListener("click", () => {
        recognizeCameraImage(
          gallery,
          image.filename,
          recognizeButton,
          feedback,
        );
      });
      actions.append(recognizeButton, deleteButton);
      card.append(link, actions);
      gallery.append(card);
    }
  } catch (error) {
    gallery.textContent = `Bilder konnten nicht geladen werden: ${error.message}`;
  }
}

async function recognizeCameraImage(gallery, filename, button, feedback) {
  button.disabled = true;
  feedback.textContent = "YOLO analysiert das Bild …";
  feedback.classList.remove("is-error");
  try {
    const response = await fetch(
      `/api/v1/camera/images/${encodeURIComponent(filename)}/recognize`,
      { method: "POST", headers: { Accept: "application/json" } },
    );
    const result = await response.json();
    if (!response.ok) {
      throw new Error(result.error || `HTTP ${response.status}`);
    }
    await loadCameraGallery(gallery, feedback);
    feedback.textContent = result.recognizedPatterns.length > 0
      ? `Erkannt: ${result.recognizedPatterns.join(", ")}. Das Bild wurde ersetzt.`
      : "Keine Objekte erkannt. Das Bild wurde mit dem YOLO-Ergebnis ersetzt.";
  } catch (error) {
    feedback.textContent = `Mustererkennung fehlgeschlagen: ${error.message}`;
    feedback.classList.add("is-error");
  } finally {
    button.disabled = false;
  }
}

async function deleteCameraImage(gallery, filename, button) {
  if (!window.confirm("Dieses Bild wirklich löschen?")) {
    return;
  }
  button.disabled = true;
  try {
    const response = await fetch(
      `/api/v1/camera/images/${encodeURIComponent(filename)}`,
      { method: "DELETE", headers: { Accept: "application/json" } },
    );
    const result = await response.json();
    if (!response.ok) {
      throw new Error(result.error || `HTTP ${response.status}`);
    }
    await loadCameraGallery(gallery);
  } catch (error) {
    gallery.textContent = `Bild konnte nicht gelöscht werden: ${error.message}`;
  } finally {
    button.disabled = false;
  }
}

async function deleteAllCameraImages(gallery, button) {
  if (!window.confirm("Alle gespeicherten Bilder wirklich löschen?")) {
    return;
  }
  button.disabled = true;
  try {
    const response = await fetch("/api/v1/camera/images", {
      method: "DELETE",
      headers: { Accept: "application/json" },
    });
    const result = await response.json();
    if (!response.ok) {
      throw new Error(result.error || `HTTP ${response.status}`);
    }
    await loadCameraGallery(gallery);
  } catch (error) {
    gallery.textContent = `Bilder konnten nicht gelöscht werden: ${error.message}`;
  } finally {
    button.disabled = false;
  }
}

function createClientCard(client) {
  const card = document.createElement("details");
  card.className = "client-card";
  card.id = `client-${client.id}`;
  const summary = document.createElement("summary");
  summary.className = "client-summary";
  const identity = document.createElement("span");
  identity.className = "client-identity";
  const name = document.createElement("strong");
  name.textContent = client.name;
  const description = document.createElement("span");
  description.textContent = client.description;
  identity.append(name, description);
  const badge = document.createElement("span");
  badge.className = `client-status status-${client.status}`;
  badge.textContent = clientStatusLabel(client.status);
  summary.append(identity, badge);
  card.append(summary);

  const content = document.createElement("div");
  content.className = "client-content";
  const message = document.createElement("p");
  message.className = "client-action-message";
  message.setAttribute("aria-live", "polite");
  let properties = null;
  if (client.data) {
    properties = document.createElement("section");
    properties.className = "client-properties";
    const heading = document.createElement("h3");
    heading.textContent = "Eigenschaften";
    properties.append(heading, createPropertyList(client.data));
  } else {
    const error = document.createElement("p");
    error.className = "client-error";
    error.textContent = client.lastError || "Clientstatus konnte nicht geladen werden.";
    content.append(error);
  }

  let chartWidget = null;
  if (client.id === "esp32-relay-01") {
    addClimateReadings(content, client);
    chartWidget = addClientChart(
      content,
      client.id,
      "Raumklima und Akku",
      ["temperatureC", "humidityPercent", "batteryVoltageV"],
    );
  } else if (client.id === "homenodes-terrace-cam-01") {
    addCameraReadings(content, client);
    chartWidget = addClientChart(
      content,
      client.id,
      "Terrassenklima",
      ["temperatureC", "humidityPercent"],
    );
  }

  const methods = Array.isArray(client.methods)
    ? client.methods.filter((item) => item.method === "POST")
    : [];
  if (methods.length > 0) {
    const controls = document.createElement("section");
    controls.className = "client-methods";
    const heading = document.createElement("h3");
    heading.textContent = "Methoden und Steuerung";
    controls.append(heading);
    const buttonGroup = document.createElement("div");
    buttonGroup.className = "client-action-buttons";
    const forms = document.createElement("div");
    forms.className = "client-setting-forms";
    const methodLabels = new Set();
    for (const item of methods) {
      const methodLabel = `${item.method} ${item.path}`;
      if (!methodLabels.has(methodLabel)) {
        methodLabels.add(methodLabel);
        const methodHeading = document.createElement("h4");
        methodHeading.className = "client-method-label";
        methodHeading.textContent = methodLabel;
        controls.append(methodHeading);
      }
      if (client.id === "esp32-relay-01" && item.path === "/api/v1/relay") {
        addMethodButton(buttonGroup, client, "POST", item.path, { state: "on" },
          "Heizungsautomatik freigeben", message);
        addMethodButton(buttonGroup, client, "POST", item.path, { state: "off" },
          "Heizung deaktivieren", message);
      } else if (client.id === "esp32-relay-01" && item.path === "/api/v1/settings") {
        const data = client.data || {};
        const currentClient = data.client || {};
        const target = data.temperatureControl || {};
        addSettingForm(forms, client, "targetTemperatureC",
          target.targetTemperatureC, message);
        addSettingForm(forms, client, "heaterEnabled",
          currentClient.heaterEnabled, message);
        addSettingForm(forms, client, "apiLoggingEnabled",
          currentClient.logEnabled, message);
      } else if (client.id === "homenodes-terrace-cam-01" &&
                 item.path === "/api/v1/light") {
        addLightControls(forms, client, message);
      } else if (client.id !== "esp32-relay-01" &&
                 client.id !== "homenodes-terrace-cam-01" &&
                 item.path === "/api/v1/relay") {
        addMethodButton(buttonGroup, client, "POST", item.path,
          { state: "on" }, "Relais einschalten", message);
        addMethodButton(buttonGroup, client, "POST", item.path,
          { state: "off" }, "Relais ausschalten", message);
      } else if (client.id !== "homenodes-terrace-cam-01" &&
                 item.path === "/api/v1/light") {
        const light = client.data && client.data.light
          ? client.data.light
          : {};
        addLightControls(forms, client, message, {
          timedMode: "timed",
          maxDuration: 1440,
        });
        if (light.automaticWindow) {
          addAutomaticLightSettingsForms(forms, client, light, message);
        }
      } else if (client.id !== "esp32-relay-01" &&
                 item.path === "/api/v1/settings") {
        const light = client.data && client.data.light
          ? client.data.light
          : {};
        if (light.automaticWindow) {
          addAutomaticLightSettingsForms(forms, client, light, message);
        }
      } else if (client.id === "homenodes-terrace-cam-01" &&
                 item.path === "/api/v1/camera") {
        const current = client.data && client.data.camera
          ? client.data.camera.mode
          : "off";
        const button = document.createElement("button");
        button.type = "button";
        button.className = "action-button";
        button.textContent = current === "auto"
          ? "Bewegungsaufnahmen deaktivieren"
          : "Bewegungsaufnahmen aktivieren";
        button.addEventListener("click", () => {
          invokeClientMethod(
            client, "POST", item.path,
            { mode: current === "auto" ? "off" : "auto" },
            message, button,
          );
        });
        buttonGroup.append(button);
      } else if (client.id === "homenodes-terrace-cam-01" &&
                 item.path === "/api/v1/camera/capture") {
        addMethodButton(buttonGroup, client, "POST", item.path, null,
          "Drei Bilder aufnehmen", message);
      }
    }
    controls.append(buttonGroup, forms, message);
    content.append(controls);
  }

  if (client.id === "homenodes-terrace-cam-01") {
    const gallerySection = document.createElement("section");
    gallerySection.className = "client-gallery";
    const galleryHeading = document.createElement("div");
    galleryHeading.className = "camera-gallery-heading";
    const heading = document.createElement("h3");
    heading.textContent = "Gespeicherte Bilder";
    const gallery = document.createElement("div");
    gallery.className = "camera-gallery";
    const feedback = document.createElement("p");
    feedback.className = "camera-gallery-feedback";
    feedback.setAttribute("aria-live", "polite");
    const deleteAllButton = document.createElement("button");
    deleteAllButton.type = "button";
    deleteAllButton.className = "secondary-button";
    deleteAllButton.textContent = "Alle Bilder löschen";
    deleteAllButton.addEventListener("click", () => {
      deleteAllCameraImages(gallery, deleteAllButton);
    });
    galleryHeading.append(heading, deleteAllButton);
    gallerySection.append(galleryHeading, feedback, gallery);
    content.append(gallerySection);
  }

  if (properties) {
    content.append(properties);
  }

  card.addEventListener("toggle", () => {
    if (!card.open) {
      return;
    }
    if (chartWidget) {
      loadGraph(chartWidget);
    }
    if (client.id === "homenodes-terrace-cam-01") {
      loadCameraGallery(
        card.querySelector(".camera-gallery"),
        card.querySelector(".camera-gallery-feedback"),
      );
    }
  });
  card.append(content);
  return card;
}

async function loadClients() {
  const expandedClients = new Set(
    Array.from(clientListElement.querySelectorAll(".client-card[open]"))
      .map((card) => card.id),
  );
  try {
    const response = await fetch("/api/v1/clients", { cache: "no-store" });
    const data = await response.json();
    if (!response.ok) {
      throw new Error(data.error || `HTTP ${response.status}`);
    }
    clientListElement.replaceChildren();
    for (let index = chartWidgets.length - 1; index >= 0; index -= 1) {
      if (!chartWidgets[index].canvas.isConnected) {
        chartWidgets.splice(index, 1);
      }
    }
    for (const client of data.clients) {
      const card = createClientCard(client);
      clientListElement.append(card);
      card.open = expandedClients.has(card.id);
    }
    if (data.clients.length === 0) {
      clientListElement.textContent = "Es sind noch keine Clients konfiguriert.";
    }
  } catch (error) {
    clientListElement.textContent = `Clients konnten nicht geladen werden: ${error.message}`;
  }
}

function graphSeries(points, keys) {
  const definitions = {
    temperatureC: { color: colors.temperature, unit: "°C", axis: "left" },
    humidityPercent: { color: colors.humidity, unit: "%", axis: "right" },
    batteryVoltageV: {
      color: colors.battery,
      unit: " V",
      axis: "right-secondary",
    },
  };
  return keys.flatMap((key) => {
    const values = points
      .map((point) => point[key])
      .filter(Number.isFinite);
    if (values.length === 0) {
      return [];
    }
    const definition = definitions[key];
    const minimum = Math.min(...values);
    const maximum = Math.max(...values);
    if (key === "batteryVoltageV") {
      const padding = Math.max(0.2, (maximum - minimum) * 0.1);
      return [{
        key,
        ...definition,
        min: Math.floor((minimum - padding) * 10) / 10,
        max: Math.ceil((maximum + padding) * 10) / 10,
      }];
    }
    if (key === "humidityPercent") {
      return [{
        key,
        ...definition,
        min: Math.max(0, Math.floor(minimum - 5)),
        max: Math.min(100, Math.ceil(maximum + 5)),
      }];
    }
    return [{
      key,
      ...definition,
      min: Math.floor(minimum - 1),
      max: Math.ceil(maximum + 1),
    }];
  });
}

function drawChart(widget, selectedIndex = -1) {
  const { canvas, messageElement, tooltipElement } = widget;
  const context = canvas.getContext("2d");
  const bounds = canvas.getBoundingClientRect();
  const scale = window.devicePixelRatio || 1;
  canvas.width = Math.round(bounds.width * scale);
  canvas.height = Math.round(bounds.height * scale);
  context.setTransform(scale, 0, 0, scale, 0, 0);

  const width = bounds.width;
  const height = bounds.height;
  const margin = { top: 12, right: 96, bottom: 34, left: 48 };
  context.clearRect(0, 0, width, height);
  const points = widget.points;

  if (points.length === 0) {
    widget.geometry = null;
    tooltipElement.hidden = true;
    messageElement.textContent =
      "Für diesen Zeitraum sind noch keine Messwerte vorhanden.";
    return;
  }
  messageElement.textContent = "";

  const times = points.map((point) => new Date(point.sampledAt).getTime());
  const minTime = Math.min(...times);
  const maxTime = Math.max(...times);
  const timeSpan = Math.max(1, maxTime - minTime);
  const series = graphSeries(points, widget.keys);
  if (series.every((item) => item.key !== "batteryVoltageV")) {
    margin.right = 48;
  }
  const plotWidth = width - margin.left - margin.right;
  const plotHeight = height - margin.top - margin.bottom;
  widget.geometry = { margin, plotWidth, plotHeight, minTime, timeSpan, times, series };

  for (let tick = 0; tick <= 4; tick += 1) {
    const x = margin.left + (plotWidth * tick) / 4;
    const y = margin.top + (plotHeight * tick) / 4;
    context.beginPath();
    context.strokeStyle = colors.grid;
    context.moveTo(margin.left, y);
    context.lineTo(width - margin.right, y);
    context.stroke();

    const timestamp = maxTime - (timeSpan * (4 - tick)) / 4;
    const date = new Date(timestamp);
    const tickLabel = Number(widget.rangeElement.value) > 24
      ? date.toLocaleDateString("de-DE", { day: "2-digit", month: "2-digit" })
      : date.toLocaleTimeString("de-DE", { hour: "2-digit", minute: "2-digit" });
    context.fillStyle = colors.text;
    context.font = "11px system-ui, sans-serif";
    context.textAlign = "center";
    context.fillText(tickLabel, x, height - 10);
  }

  for (const item of series) {
    const valueRange = Math.max(1, item.max - item.min);
    for (let tick = 0; tick <= 4; tick += 1) {
      const value = item.max - (valueRange * tick) / 4;
      const y = margin.top + (plotHeight * tick) / 4;
      context.fillStyle = item.color;
      context.font = "10px system-ui, sans-serif";
      if (item.axis === "left") {
        context.textAlign = "right";
        context.fillText(`${value.toFixed(0)}${item.unit}`, margin.left - 7, y + 4);
      } else {
        context.textAlign = "left";
        const axisOffset = item.axis === "right-secondary" ? 46 : 6;
        context.fillText(
          `${value.toFixed(item.axis === "right-secondary" ? 1 : 0)}${item.unit}`,
          width - margin.right + axisOffset,
          y + 4,
        );
      }
    }

    context.beginPath();
    context.strokeStyle = item.color;
    context.lineWidth = 2;
    let previousPointIsValid = false;
    let validPointCount = 0;
    let onlyPoint = null;
    points.forEach((point, index) => {
      const value = point[item.key];
      if (!Number.isFinite(value)) {
        previousPointIsValid = false;
        return;
      }
      const x = margin.left + ((times[index] - minTime) / timeSpan) * plotWidth;
      const y = margin.top + ((item.max - value) / valueRange) * plotHeight;
      validPointCount += 1;
      onlyPoint = { x, y };
      if (!previousPointIsValid) {
        context.moveTo(x, y);
      } else {
        context.lineTo(x, y);
      }
      previousPointIsValid = true;
    });
    context.stroke();
    if (validPointCount === 1 && onlyPoint) {
      context.beginPath();
      context.fillStyle = item.color;
      context.arc(onlyPoint.x, onlyPoint.y, 3, 0, Math.PI * 2);
      context.fill();
    }

    if (selectedIndex >= 0 && Number.isFinite(points[selectedIndex][item.key])) {
      const selectedPoint = points[selectedIndex];
      const x =
        margin.left +
        ((times[selectedIndex] - minTime) / timeSpan) * plotWidth;
      const y =
        margin.top +
        ((item.max - selectedPoint[item.key]) / valueRange) * plotHeight;
      context.beginPath();
      context.fillStyle = "#fff";
      context.strokeStyle = item.color;
      context.lineWidth = 2;
      context.arc(x, y, 4, 0, Math.PI * 2);
      context.fill();
      context.stroke();
    }
  }

  if (selectedIndex >= 0) {
    const x =
      margin.left +
      ((times[selectedIndex] - minTime) / timeSpan) * plotWidth;
    context.beginPath();
    context.setLineDash([4, 4]);
    context.strokeStyle = "#7b8981";
    context.moveTo(x, margin.top);
    context.lineTo(x, height - margin.bottom);
    context.stroke();
    context.setLineDash([]);
  }
}

function updateTooltip(widget, event) {
  if (!widget.geometry || widget.points.length === 0) {
    return;
  }

  const pointerX = event.offsetX;
  const { margin, plotWidth, minTime, timeSpan, times } = widget.geometry;
  const hoveredTime = minTime + ((pointerX - margin.left) / plotWidth) * timeSpan;
  let nearestIndex = 0;
  let nearestDistance = Infinity;
  times.forEach((timestamp, index) => {
    const distance = Math.abs(timestamp - hoveredTime);
    if (distance < nearestDistance) {
      nearestDistance = distance;
      nearestIndex = index;
    }
  });

  const point = widget.points[nearestIndex];
  drawChart(widget, nearestIndex);
  const valueLabels = {
    temperatureC: ["Temperatur", "°C", 1],
    humidityPercent: ["Luftfeuchtigkeit", "%", 1],
    batteryVoltageV: ["Akku-Spannung", "V", 2],
  };
  widget.tooltipElement.textContent = [
    formatTime(point.sampledAt),
    ...widget.keys
      .filter((key) => Number.isFinite(point[key]))
      .map((key) => {
        const [label, unit, decimals] = valueLabels[key];
        return `${label}: ${point[key].toFixed(decimals)} ${unit}`;
      }),
  ].join("\n");
  const tooltipElement = widget.tooltipElement;
  tooltipElement.hidden = false;
  const tooltipWidth = tooltipElement.offsetWidth;
  const left = Math.min(
    Math.max(8, pointerX + 12),
    widget.canvas.clientWidth - tooltipWidth - 8,
  );
  tooltipElement.style.left = `${left}px`;
  tooltipElement.style.top = "8px";
}

async function loadGraph(widget) {
  try {
    const response = await fetch(
      `/api/v1/readings?clientId=${encodeURIComponent(widget.clientId)}` +
        `&hours=${encodeURIComponent(widget.rangeElement.value)}`,
      { cache: "no-store" },
    );
    if (!response.ok) {
      throw new Error(`Messwerte HTTP ${response.status}`);
    }
    const data = await response.json();
    widget.points = data.points;
    drawChart(widget);
    if (data.points.length >= data.retainedRecords) {
      widget.messageElement.textContent =
        `Es werden höchstens die letzten ${data.retainedRecords.toLocaleString("de-DE")} Messwerte gespeichert.`;
    }
  } catch (error) {
    widget.messageElement.textContent =
      `Grafik konnte nicht geladen werden: ${error.message}`;
  }
}

async function refresh() {
  await Promise.all([loadStatus(), loadClients()]);
}

refreshClientsButton.addEventListener("click", loadClients);
window.addEventListener("resize", () => {
  chartWidgets.forEach((widget) => {
    if (widget.canvas.isConnected && widget.canvas.clientWidth > 0) {
      drawChart(widget);
    }
  });
});
refresh();
window.setInterval(refresh, 60000);
