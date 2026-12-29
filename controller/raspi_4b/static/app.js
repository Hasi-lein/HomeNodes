const securityPanel = document.getElementById("security-panel");
const discoveryMessage = document.getElementById("discovery-message");
const clientList = document.getElementById("client-list");
const refreshButton = document.getElementById("refresh-clients");
const valueSettingsDialog = document.getElementById("value-settings-dialog");
const valueSettingsTitle = document.getElementById("value-settings-title");
const valueSettingsList = document.getElementById("value-settings-list");
const valueSettingsFeedback = document.getElementById("value-settings-feedback");
const actuatorSettingsList = document.getElementById("actuator-settings-list");
const clientSettingsList = document.getElementById("client-settings-list");
const certificateSettingsForm = document.getElementById(
  "certificate-settings-form",
);
const closeValueSettingsButton = document.getElementById("close-value-settings");
const clientCards = new Map();
let refreshTimer = null;
let emptyClientMessage = null;
let lastDashboardUnlocked = null;

function createElement(tag, className, text) {
  const element = document.createElement(tag);
  if (className) {
    element.className = className;
  }
  if (text !== undefined) {
    element.textContent = text;
  }
  return element;
}

function addField(form, labelText, name, type, autocomplete) {
  const label = createElement("label", "field-label", labelText);
  const input = document.createElement("input");
  input.name = name;
  input.type = type;
  input.autocomplete = autocomplete;
  input.required = true;
  label.append(input);
  form.append(label);
  return input;
}

async function postJson(path, body) {
  const response = await fetch(path, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      Accept: "application/json",
    },
    body: JSON.stringify(body),
  });
  const result = await response.json();
  if (!response.ok) {
    throw new Error(result.error || `HTTP ${response.status}`);
  }
  return result;
}

function addFormFeedback(form) {
  const feedback = createElement("p", "form-feedback");
  feedback.setAttribute("aria-live", "polite");
  form.append(feedback);
  return feedback;
}

function createUnlockForm(security, initialize) {
  const form = createElement("form", "security-form");
  const heading = createElement(
    "h3",
    "",
    initialize ? "Controller einrichten" : "Controller entsperren",
  );
  form.append(heading);
  const passphrase = addField(
    form,
    initialize ? "Neue Master-Passphrase" : "Master-Passphrase",
    "masterPassphrase",
    "password",
    "off",
  );
  passphrase.minLength = security.minimumPassphraseLength;
  passphrase.autocomplete = "off";

  let setupToken;
  let confirmation;
  if (initialize) {
    setupToken = addField(
      form,
      "Einmaliger Einrichtungscode aus dem Container-Log",
      "setupToken",
      "password",
      "off",
    );
    confirmation = addField(
      form,
      "Master-Passphrase wiederholen",
      "confirmMasterPassphrase",
      "password",
      "new-password",
    );
    confirmation.minLength = security.minimumPassphraseLength;
  }

  const submit = createElement(
    "button",
    "action-button",
    initialize ? "Sicher einrichten und starten" : "Entsperren und starten",
  );
  submit.type = "submit";
  form.append(submit);
  const feedback = addFormFeedback(form);
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    if (confirmation && passphrase.value !== confirmation.value) {
      feedback.textContent = "Die Master-Passphrasen stimmen nicht überein.";
      feedback.classList.add("is-error");
      return;
    }
    submit.disabled = true;
    feedback.textContent = "Controller wird entsperrt …";
    feedback.classList.remove("is-error");
    const payload = { masterPassphrase: passphrase.value };
    if (initialize) {
      payload.setupToken = setupToken.value;
      payload.confirmMasterPassphrase = confirmation.value;
    }
    try {
      const result = await postJson("/api/v1/security/unlock", payload);
      if (setupToken) setupToken.value = "";
      passphrase.value = "";
      if (confirmation) confirmation.value = "";
      feedback.textContent = result.message;
      await refreshDashboard();
    } catch (error) {
      feedback.textContent = `Entsperren fehlgeschlagen: ${error.message}`;
      feedback.classList.add("is-error");
    } finally {
      submit.disabled = false;
    }
  });
  return form;
}

function renderSecurity(security) {
  securityPanel.replaceChildren();
  const header = createElement("div", "security-heading");
  const title = createElement("h2", "", "Controller-Sicherheit");
  title.id = "security-heading";
  header.append(
    title,
    createElement(
      "span",
      security.unlocked ? "client-status status-configured" : "client-status",
      security.unlocked ? "Entsperrt · Statusabfragen aktiv" : "Gesperrt",
    ),
  );
  securityPanel.append(header);
  if (!security.initialized) {
    securityPanel.append(
      createElement(
        "p",
        "form-hint",
        `Ersteinrichtung: Lege eine Master-Passphrase mit mindestens ${security.minimumPassphraseLength} Zeichen fest. Die Passphrase wird nicht gespeichert.`,
      ),
      createUnlockForm(security, true),
    );
    return;
  }
  if (!security.unlocked) {
    securityPanel.append(
      createElement(
        "p",
        "form-hint",
        "Nach jedem Containerstart müssen die verschlüsselten Zugangsdaten manuell entsperrt werden.",
      ),
      createUnlockForm(security, false),
    );
    return;
  }

  const description = createElement(
    "p",
    "form-hint",
    "Der Schlüssel liegt nur im Speicher dieses Prozesses. Client-Zugangsdaten und Statusantworten werden verschlüsselt gespeichert.",
  );
  const actions = createElement("div", "security-actions");
  const lockButton = createElement("button", "secondary-button", "Controller sperren");
  lockButton.type = "button";
  lockButton.addEventListener("click", async () => {
    lockButton.disabled = true;
    try {
      await postJson("/api/v1/security/lock", {});
      await refreshDashboard();
    } catch (error) {
      discoveryMessage.hidden = false;
      discoveryMessage.textContent = `Sperren fehlgeschlagen: ${error.message}`;
    } finally {
      lockButton.disabled = false;
    }
  });
  actions.append(lockButton);
  securityPanel.append(description, actions);
}

function updateRefreshTimer(unlocked) {
  if (unlocked && refreshTimer === null) {
    refreshTimer = window.setInterval(refreshDashboard, 15000);
  } else if (!unlocked && refreshTimer !== null) {
    window.clearInterval(refreshTimer);
    refreshTimer = null;
  }
}

function createCertificateForm(client) {
  const form = createElement("form", "certificate-form");
  const fileLabel = createElement(
    "label",
    "field-label",
    "Öffentliches Serverzertifikat (PEM)",
  );
  const fileInput = document.createElement("input");
  fileInput.type = "file";
  fileInput.accept = ".pem,.crt,application/x-pem-file";
  fileInput.required = true;
  fileLabel.append(fileInput);
  const submit = createElement(
    "button",
    "action-button",
    client.certificateUploaded ? "Zertifikat ersetzen" : "Zertifikat speichern",
  );
  submit.type = "submit";
  form.append(fileLabel, submit);
  const feedback = addFormFeedback(form);
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    const file = fileInput.files && fileInput.files[0];
    if (!file) return;
    submit.disabled = true;
    feedback.textContent = "Zertifikat wird geprüft und gespeichert …";
    feedback.classList.remove("is-error");
    try {
      const data = new FormData();
      data.append("certificate", file, file.name);
      const response = await fetch(
        `/api/v1/clients/${encodeURIComponent(client.id)}/certificate`,
        { method: "POST", body: data },
      );
      const result = await response.json();
      if (!response.ok) {
        throw new Error(result.error || `HTTP ${response.status}`);
      }
      feedback.textContent = result.message;
      await refreshClient(client.id);
    } catch (error) {
      feedback.textContent = `Upload fehlgeschlagen: ${error.message}`;
      feedback.classList.add("is-error");
    } finally {
      submit.disabled = false;
    }
  });
  return form;
}

function createSettingsForm(client) {
  const form = createElement("form", "security-form client-settings-form");
  form.append(
    createElement("h4", "", client.hostname),
    createElement(
      "p",
      "form-hint",
      "API-Benutzer und Passwort nur ausfüllen, wenn sie geändert werden sollen; beide Felder leer lassen, um nur das Intervall zu speichern. Das Passwort auf dem ESP32 wird nicht geändert.",
    ),
  );
  const apiUser = addField(form, "API-Benutzer", "apiUser", "text", "off");
  const apiPassword = addField(
    form,
    "API-Passwort",
    "apiPassword",
    "password",
    "new-password",
  );
  apiUser.required = false;
  apiPassword.required = false;
  apiUser.placeholder = "Leer lassen, um beizubehalten";
  apiPassword.placeholder = "Leer lassen, um beizubehalten";
  const refreshInterval = addField(
    form,
    "Aktualisierungsintervall (Sekunden)",
    "refreshIntervalSeconds",
    "number",
    "off",
  );
  refreshInterval.min = 15;
  refreshInterval.max = 3600;
  refreshInterval.step = 1;
  refreshInterval.value = client.refreshIntervalSeconds || 60;

  const submit = createElement("button", "secondary-button", "Einstellungen speichern");
  submit.type = "submit";
  form.append(submit);
  const feedback = addFormFeedback(form);
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    submit.disabled = true;
    feedback.textContent = "Verschlüsselt speichern …";
    feedback.classList.remove("is-error");
    try {
      const result = await postJson(
        `/api/v1/clients/${encodeURIComponent(client.id)}/settings`,
        {
          apiUser: apiUser.value,
          apiPassword: apiPassword.value,
          refreshIntervalSeconds: Number(refreshInterval.value),
        },
      );
      apiUser.value = "";
      apiPassword.value = "";
      feedback.textContent = result.message;
      await refreshClient(client.id);
    } catch (error) {
      feedback.textContent = `Speichern fehlgeschlagen: ${error.message}`;
      feedback.classList.add("is-error");
    } finally {
      submit.disabled = false;
    }
  });
  return form;
}

function renderStatus(container, client) {
  container.replaceChildren();
  if (!client.credentialConfigured) {
    container.append(
      createElement(
        "p",
        "client-list-message",
        "Für diesen Client sind noch keine API-Zugangsdaten hinterlegt.",
      ),
    );
    return;
  }
  const status = client.status;
  if (!status || !status.data) {
    container.append(
      createElement(
        "p",
        "client-list-message",
        "Warte auf die erste Statusantwort …",
      ),
    );
    return;
  }
  const visibleValues = (client.sensorValues || []).filter(
    (value) => value.visibility !== "off",
  );
  const visibleActuatorValues = (client.actuatorValues || []).filter(
    (value) => value.visibility === "visible",
  );
  if (visibleValues.length === 0 && visibleActuatorValues.length === 0) {
    container.append(
      createElement(
        "p",
        "client-list-message",
        "Keine sichtbaren Sensor- oder Aktorwerte konfiguriert.",
      ),
    );
  } else {
    const grid = createElement("div", "sensor-value-grid");
    for (const value of visibleValues) {
      grid.append(createSensorValueCard(value));
    }
    for (const value of visibleActuatorValues) {
      grid.append(createActuatorValueCard(value));
    }
    container.append(grid);
  }
  container.append(
    createElement(
      "p",
      "status-time",
      status.lastSuccessAt
        ? `Letzte erfolgreiche Abfrage: ${status.lastSuccessAt}`
        : "",
    ),
  );
  if (status && status.lastError) {
    container.append(
      createElement(
        "p",
        "is-error status-error",
        `Letzter Fehler (${status.lastAttemptAt || "unbekannt"}): ${status.lastError}`,
      ),
    );
  }
}

function graphNumber(value) {
  if (typeof value === "boolean") return value ? 1 : 0;
  if (typeof value === "string") {
    const normalized = value.toLowerCase();
    if (normalized === "true") return 1;
    if (normalized === "false") return 0;
    if (!normalized.trim()) return null;
  }
  const number = Number(value);
  return Number.isFinite(number) ? number : null;
}

function createValueGraph(value) {
  const samples = (value.history || [])
    .map((entry) => ({ ...entry, numericValue: graphNumber(entry.value) }))
    .filter((entry) => entry.numericValue !== null);
  if (samples.length === 0) {
    return createElement(
      "p",
      "sensor-value-meta",
      "Warte auf Messpunkte für den Graphen.",
    );
  }
  const chart = createElement("div", "sensor-value-chart");
  const legend = createElement("div", "sensor-value-legend");
  const legendMarker = createElement("span", "sensor-value-legend-marker");
  const legendText = createElement(
    "span",
    "",
    `${value.valueName} (${value.valueType || "Wert"})`,
  );
  legend.append(legendMarker, legendText);

  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  svg.classList.add("sensor-value-graph");
  svg.setAttribute("viewBox", "0 0 400 120");
  svg.setAttribute("role", "img");
  svg.setAttribute("aria-label", "Messwertverlauf");
  const minimum = Math.min(...samples.map((sample) => sample.numericValue));
  const maximum = Math.max(...samples.map((sample) => sample.numericValue));
  const range = maximum - minimum || 1;
  const points = samples.map((sample, index) => {
    const x = samples.length === 1
      ? 394
      : 6 + (index * 388) / (samples.length - 1);
    const y = 110 - ((sample.numericValue - minimum) / range) * 100;
    return { x, y, sample };
  });
  const idlePointRadius = points.length === 1 ? "4" : "2.5";
  if (points.length === 1) {
    const point = document.createElementNS(
      "http://www.w3.org/2000/svg",
      "circle",
    );
    point.setAttribute("cx", "394");
    point.setAttribute("cy", String(points[0].y));
    point.setAttribute("r", "4");
    point.classList.add("graph-point");
    svg.append(point);
  } else {
    const line = document.createElementNS(
      "http://www.w3.org/2000/svg",
      "polyline",
    );
    line.setAttribute(
      "points",
      points.map((point) => `${point.x},${point.y}`).join(" "),
    );
    svg.append(line);
    for (const point of points) {
      const marker = document.createElementNS(
        "http://www.w3.org/2000/svg",
        "circle",
      );
      marker.setAttribute("cx", String(point.x));
      marker.setAttribute("cy", String(point.y));
      marker.setAttribute("r", "2.5");
      marker.classList.add("graph-point");
      svg.append(marker);
    }
  }
  const tooltip = createElement("div", "sensor-value-tooltip");
  tooltip.setAttribute("role", "status");
  tooltip.hidden = true;
  chart.append(legend, svg, tooltip);

  chart.addEventListener("pointermove", (event) => {
    const bounds = svg.getBoundingClientRect();
    if (!bounds.width || !bounds.height) return;
    const pointerX = ((event.clientX - bounds.left) / bounds.width) * 400;
    const pointerY = ((event.clientY - bounds.top) / bounds.height) * 120;
    let nearestPoint = null;
    let nearestDistance = Infinity;
    for (const point of points) {
      const distance = Math.hypot(
        ((point.x - pointerX) * bounds.width) / 400,
        ((point.y - pointerY) * bounds.height) / 120,
      );
      if (distance < nearestDistance) {
        nearestDistance = distance;
        nearestPoint = point;
      }
    }
    if (!nearestPoint || nearestDistance > 24) {
      tooltip.hidden = true;
      svg.querySelectorAll(".graph-point.is-active").forEach((marker) => {
        marker.classList.remove("is-active");
        marker.setAttribute("r", idlePointRadius);
      });
      return;
    }
    svg.querySelectorAll(".graph-point.is-active").forEach((marker) => {
      marker.classList.remove("is-active");
      marker.setAttribute("r", idlePointRadius);
    });
    const markerIndex = points.indexOf(nearestPoint);
    const markers = svg.querySelectorAll(".graph-point");
    if (markers.length > markerIndex) {
      markers[markerIndex].classList.add("is-active");
      markers[markerIndex].setAttribute("r", "5");
    }
    tooltip.textContent = [
      formatSampleTime(nearestPoint.sample.sampledAt),
      `${value.valueName}: ${nearestPoint.sample.value}`,
    ].join("\n");
    tooltip.hidden = false;
    const maxLeft = Math.max(8, chart.clientWidth - tooltip.offsetWidth - 8);
    const left = Math.min(
      Math.max(8, event.clientX - chart.getBoundingClientRect().left + 12),
      maxLeft,
    );
    tooltip.style.left = `${left}px`;
    tooltip.style.top = "8px";
  });
  chart.addEventListener("pointerleave", () => {
    tooltip.hidden = true;
    svg.querySelectorAll(".graph-point.is-active").forEach((marker) => {
      marker.classList.remove("is-active");
      marker.setAttribute("r", idlePointRadius);
    });
  });
  return chart;
}

function formatSampleTime(timestamp) {
  const date = new Date(timestamp);
  if (Number.isNaN(date.getTime())) return String(timestamp || "Unbekannt");
  return date.toLocaleString("de-DE", {
    day: "2-digit",
    month: "2-digit",
    year: "numeric",
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
  });
}

function createValueTable(value) {
  const wrapper = createElement("div", "sensor-value-table-wrap");
  const table = document.createElement("table");
  table.className = "sensor-value-table";
  const head = document.createElement("thead");
  const headerRow = document.createElement("tr");
  headerRow.append(
    createElement("th", "", "Zeit"),
    createElement("th", "", "Wert"),
  );
  head.append(headerRow);
  const body = document.createElement("tbody");
  for (const sample of [...(value.history || [])].reverse()) {
    const row = document.createElement("tr");
    row.append(
      createElement("td", "", formatSampleTime(sample.sampledAt)),
      createElement("td", "", String(sample.value)),
    );
    body.append(row);
  }
  table.append(head, body);
  wrapper.append(table);
  if (body.childElementCount === 0) {
    wrapper.append(
      createElement("p", "sensor-value-meta", "Noch keine Messungen gespeichert."),
    );
  }
  return wrapper;
}

function createSensorValueCard(value) {
  const card = createElement("article", "sensor-value-card");
  card.style.gridColumn = `span ${Number(value.widthPercent || 50) / 25}`;
  if (value.missing) {
    card.classList.add("is-missing");
  }
  card.append(
    createElement(
      "h4",
      "sensor-value-title",
      `${value.sensorName} · ${value.valueName}`,
    ),
    createElement(
      "p",
      "sensor-value-reading",
      value.missing ? "—" : String(value.value),
    ),
    createElement(
      "p",
      "sensor-value-meta",
      `${value.valueType || "Wert"} · ${
        value.visibility === "graph" || value.visibility === "table"
          ? `${(value.history || []).length}/${value.maxEntries} Einträge`
          : "Aktueller Wert"
      }`,
    ),
  );
  if (value.missing) {
    card.append(
      createElement(
        "p",
        "sensor-value-error",
        "Fehler: Dieser Wert fehlt in der Statusantwort.",
      ),
    );
  }
  if (value.visibility === "graph") {
    card.append(createValueGraph(value));
  } else if (value.visibility === "table") {
    card.append(createValueTable(value));
  }
  return card;
}

function formatActuatorValue(value) {
  if (value.missing) return "—";
  if (Array.isArray(value.value)) {
    if (value.value.length === 0) return "Keine Zeitregeln";
    return value.value.map((rule) => {
      const duration = rule.runOnDurationMinutes === undefined
        ? ""
        : ` · ${rule.runOnDurationMinutes} min`;
      return `${rule.startTime}–${rule.endTime}: ${rule.operatingMode}${duration}`;
    }).join("; ");
  }
  if (typeof value.value === "boolean") {
    return value.value ? "An" : "Aus";
  }
  if (value.value && typeof value.value === "object") {
    return JSON.stringify(value.value);
  }
  return String(value.value ?? "—");
}

function formatEnumOption(option) {
  if (option === "on") return "Ein";
  if (option === "off") return "Aus";
  if (option === "auto") return "Auto";
  return option;
}

function createActuatorEnumButton(value) {
  const options = Array.isArray(value.options)
    ? value.options.filter((option) => typeof option === "string")
    : [];
  const button = createElement(
    "button",
    "action-button actuator-enum-button",
    formatEnumOption(String(value.value ?? "—")),
  );
  const feedback = createElement("p", "value-settings-feedback");
  button.type = "button";
  button.disabled = value.missing || options.length < 2;
  let currentValue = String(value.value ?? "");
  button.setAttribute(
    "aria-label",
    `${value.valueLabel}: ${formatEnumOption(currentValue || "unbekannt")}. Zum Ändern klicken.`,
  );
  button.addEventListener("click", async () => {
    const currentIndex = options.indexOf(currentValue);
    const nextValue = options[(currentIndex + 1 + options.length) % options.length];
    button.disabled = true;
    feedback.textContent = "Wird gespeichert …";
    feedback.classList.remove("is-error");
    try {
      await postJson(
        `/api/v1/clients/${encodeURIComponent(value.clientId)}/actuators/` +
          `${encodeURIComponent(value.actuatorId)}/settings/` +
          encodeURIComponent(value.fieldId),
        { value: nextValue },
      );
      currentValue = nextValue;
      button.textContent = formatEnumOption(nextValue);
      button.setAttribute(
        "aria-label",
        `${value.valueLabel}: ${formatEnumOption(nextValue)}. Zum Ändern klicken.`,
      );
      await refreshClient(value.clientId);
    } catch (error) {
      feedback.textContent = `Änderung fehlgeschlagen: ${error.message}`;
      feedback.classList.add("is-error");
    } finally {
      button.disabled = false;
    }
  });
  return { button, feedback };
}

function createActuatorValueCard(value) {
  const card = createElement("article", "sensor-value-card actuator-value-card");
  card.style.gridColumn = "span 2";
  if (value.missing) {
    card.classList.add("is-missing");
  }
  card.append(
    createElement(
      "h4",
      "sensor-value-title",
      `${value.actuatorName} · ${value.valueLabel}`,
    ),
  );
  if (value.valueType === "enum" && Array.isArray(value.options)) {
    const control = createActuatorEnumButton(value);
    card.append(control.button, control.feedback);
  } else {
    card.append(
      createElement("p", "sensor-value-reading", formatActuatorValue(value)),
    );
  }
  card.append(
    createElement(
      "p",
      "sensor-value-meta",
      `${value.valueType || "Wert"} · Aktorwert`,
    ),
  );
  return card;
}

function createClientCard(client, unlocked) {
  const card = createElement("article", "client-card");
  const heading = createElement("div", "client-heading");
  const identity = createElement("div", "client-identity");
  const title = createElement("h2", "", client.hostname);
  const address = createElement("p", "client-address");
  identity.append(title, address);
  const headerActions = createElement("div", "client-header-actions");
  const certificateStatus = createElement("span", "certificate-status-icon");
  certificateStatus.setAttribute("role", "img");
  const settingsButton = createElement(
    "button",
    "secondary-button client-settings-button",
    "⚙",
  );
  settingsButton.type = "button";
  settingsButton.addEventListener("click", () => {
    valueSettingsDialog.showModal();
    loadValueSettings(client.id);
  });
  headerActions.append(certificateStatus, settingsButton);
  heading.append(identity, headerActions);
  const details = createElement("p", "service-details");
  const statusContainer = createElement("div", "client-status-content");
  card.append(heading, details, statusContainer);
  const entry = {
    element: card,
    title,
    address,
    certificateStatus,
    settingsButton,
    details,
    statusContainer,
    unlocked: null,
    timer: null,
    timerInterval: null,
  };
  clientCards.set(client.id, entry);
  updateClientCard(client, unlocked);
  return entry;
}

function updateClientCard(client, unlocked, updateStatus = true) {
  let entry = clientCards.get(client.id);
  if (!entry) {
    entry = createClientCard(client, unlocked);
  }
  const accessChanged = entry.unlocked !== unlocked;
  entry.title.textContent = client.hostname;
  entry.address.textContent =
    (client.addresses || []).join(", ") || "IP-Adresse unbekannt";
  const certificateLabel = client.certificateUploaded
    ? "Zertifikat hinterlegt"
    : "Zertifikat fehlt";
  entry.certificateStatus.textContent = client.certificateUploaded ? "✓" : "!";
  entry.certificateStatus.title = certificateLabel;
  entry.certificateStatus.setAttribute("aria-label", certificateLabel);
  entry.certificateStatus.className = client.certificateUploaded
    ? "certificate-status-icon status-configured"
    : "certificate-status-icon";
  entry.settingsButton.hidden = !unlocked;
  entry.settingsButton.title = `Einstellungen für ${client.hostname}`;
  entry.settingsButton.setAttribute(
    "aria-label",
    `Einstellungen für ${client.hostname}`,
  );
  entry.details.textContent = `HTTPS-Dienst · Port ${client.port}`;
  if (accessChanged || updateStatus) {
    if (unlocked) {
      renderStatus(entry.statusContainer, client);
    } else {
      entry.statusContainer.replaceChildren(
        createElement(
          "p",
          "form-hint",
          "Controller entsperren, um Statusabfragen zu starten und Zertifikate zu verwalten.",
        ),
      );
    }
  }
  if (accessChanged) {
    entry.unlocked = unlocked;
  }
  if (unlocked) {
    configureClientTimer(
      client.id,
      client.credentialConfigured
        ? client.refreshIntervalSeconds || 60
        : 0,
    );
  } else {
    configureClientTimer(client.id, 0);
  }
}

function configureClientTimer(clientId, intervalSeconds, force = false) {
  const entry = clientCards.get(clientId);
  if (!entry) return;
  if (!intervalSeconds) {
    if (entry.timer !== null) {
      window.clearInterval(entry.timer);
      entry.timer = null;
      entry.timerInterval = null;
    }
    return;
  }
  if (!force && entry.timerInterval === intervalSeconds) return;
  if (entry.timer !== null) {
    window.clearInterval(entry.timer);
  }
  entry.timerInterval = intervalSeconds;
  entry.timer = window.setInterval(
    () => refreshClient(clientId),
    intervalSeconds * 1000,
  );
}

async function refreshClient(clientId) {
  const entry = clientCards.get(clientId);
  if (!entry || !entry.unlocked) return;
  try {
    const response = await fetch(
      `/api/v1/clients/${encodeURIComponent(clientId)}`,
      { cache: "no-store" },
    );
    const result = await response.json();
    if (!response.ok) {
      throw new Error(result.error || `HTTP ${response.status}`);
    }
    updateClientCard(result.client, result.unlocked);
  } catch (error) {
    entry.statusContainer.append(
      createElement(
        "p",
        "is-error status-error",
        `Client konnte nicht aktualisiert werden: ${error.message}`,
      ),
    );
  }
}

function syncClientList(clients, unlocked, refreshStatuses = false) {
  const currentIds = new Set(
    clients.map((client) => client.id).filter((id) => typeof id === "string"),
  );
  for (const [clientId, entry] of clientCards) {
    if (!currentIds.has(clientId)) {
      configureClientTimer(clientId, 0);
      entry.element.remove();
      clientCards.delete(clientId);
    }
  }
  if (clients.length === 0) {
    if (emptyClientMessage === null) {
      emptyClientMessage = createElement(
        "p",
        "client-list-message",
        "Noch keine HTTPS-Clients per mDNS gefunden. Geräte müssen im selben lokalen Netz sein und ihren HTTPS-Dienst per mDNS ankündigen.",
      );
      clientList.append(emptyClientMessage);
    }
    return;
  }
  if (emptyClientMessage !== null) {
    emptyClientMessage.remove();
    emptyClientMessage = null;
  }
  for (const client of clients) {
    let entry = clientCards.get(client.id);
    const isNew = !entry;
    if (entry) {
      updateClientCard(client, unlocked, false);
    } else {
      entry = createClientCard(client, unlocked);
    }
    if (!entry.element.isConnected) {
      clientList.append(entry.element);
    }
    if (unlocked && (isNew || refreshStatuses)) {
      refreshClient(client.id);
    }
  }
}

function createSettingsSelect(labelText, options, selectedValue) {
  const label = createElement("label", "", labelText);
  const select = document.createElement("select");
  for (const option of options) {
    const element = document.createElement("option");
    element.value = option.value;
    element.textContent = option.label;
    select.append(element);
  }
  select.value = String(selectedValue);
  label.append(select);
  return { label, select };
}

function createValueSettingsRow(value) {
  const form = createElement("form", "value-settings-row");
  const name = createElement(
    "div",
    "value-settings-name",
    value.valueName,
  );
  name.append(
    createElement(
      "small",
      "",
      `${value.valueType || "Wert"} · ${value.widthPercent}% Breite`,
    ),
  );
  const visibility = createSettingsSelect(
    "Sichtbarkeit",
    [
      { value: "off", label: "Aus" },
      { value: "on", label: "Ein" },
      { value: "graph", label: "Ein/Graph" },
      { value: "table", label: "Tabelle" },
      { value: "delete", label: "Löschen" },
    ],
    value.visibility,
  );
  const maxEntriesLabel = createElement(
    "label",
    "",
    "Max. gespeicherte Messungen",
  );
  const maxEntries = document.createElement("input");
  maxEntries.type = "number";
  maxEntries.min = 10;
  maxEntries.max = 1000;
  maxEntries.step = 1;
  maxEntries.value = value.maxEntries || 100;
  maxEntries.required = true;
  maxEntriesLabel.append(maxEntries);
  const updateMaxEntriesVisibility = () => {
    maxEntriesLabel.hidden = !["graph", "table"].includes(
      visibility.select.value,
    );
  };
  visibility.select.addEventListener("change", updateMaxEntriesVisibility);
  updateMaxEntriesVisibility();

  const width = createSettingsSelect(
    "Kachelbreite",
    [
      { value: "25", label: "25%" },
      { value: "50", label: "50%" },
      { value: "100", label: "100%" },
    ],
    value.widthPercent || 50,
  );
  const submit = createElement("button", "secondary-button", "Speichern");
  submit.type = "submit";
  const feedback = createElement("p", "value-settings-feedback");
  feedback.setAttribute("aria-live", "polite");
  form.append(name, visibility.label, maxEntriesLabel, width.label, submit, feedback);
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    submit.disabled = true;
    valueSettingsFeedback.textContent = "Einstellungen werden gespeichert …";
    valueSettingsFeedback.classList.remove("is-error");
    try {
      const result = await postJson("/api/v1/value-settings", {
        clientId: value.clientId,
        sensorId: value.sensorId,
        sensorName: value.sensorName,
        valueName: value.valueName,
        valueType: value.valueType || "unknown",
        visibility: visibility.select.value,
        maxEntries: Number(maxEntries.value),
        widthPercent: Number(width.select.value),
      });
      valueSettingsFeedback.textContent = result.message;
      const clientEntry = clientCards.get(value.clientId);
      if (clientEntry) {
        await refreshClient(value.clientId);
      }
      await loadValueSettings(value.clientId, false);
    } catch (error) {
      feedback.textContent = `Speichern fehlgeschlagen: ${error.message}`;
      feedback.classList.add("is-error");
    } finally {
      submit.disabled = false;
    }
  });
  return form;
}

function renderValueSettings(values) {
  valueSettingsList.replaceChildren();
  if (values.length === 0) {
    valueSettingsList.append(
      createElement(
        "p",
        "client-list-message",
        "Noch keine Sensorwerte empfangen. Sobald ein Client Messwerte liefert, erscheinen sie hier.",
      ),
    );
    return;
  }
  const groups = new Map();
  for (const value of values) {
    const key = `${value.clientId}\u0000${value.sensorId}`;
    if (!groups.has(key)) {
      groups.set(key, {
        clientName: value.clientName || value.clientId,
        sensorName: value.sensorName || value.sensorId,
        values: [],
      });
    }
    groups.get(key).values.push(value);
  }
  for (const group of groups.values()) {
    const section = createElement("section", "value-settings-group");
    section.append(
      createElement("h3", "", group.sensorName),
      createElement("p", "value-settings-group-title", group.clientName),
    );
    for (const value of group.values) {
      section.append(createValueSettingsRow(value));
    }
    valueSettingsList.append(section);
  }
}

function createActuatorVisibilityRow(value) {
  const form = createElement(
    "form",
    "value-settings-row actuator-visibility-row",
  );
  const name = createElement("div", "value-settings-name", value.valueLabel);
  name.append(
    createElement("small", "", `${value.valueType || "Wert"} · ${value.fieldId}`),
  );
  const visibility = createSettingsSelect(
    "Anzeige",
    [
      { value: "visible", label: "Im Client anzeigen" },
      { value: "settingsOnly", label: "Nur in Einstellungen" },
    ],
    value.visibility,
  );
  const submit = createElement("button", "secondary-button", "Speichern");
  submit.type = "submit";
  const feedback = createElement("p", "value-settings-feedback");
  feedback.setAttribute("aria-live", "polite");
  form.append(name, visibility.label, submit, feedback);
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    submit.disabled = true;
    feedback.textContent = "Anzeigeeinstellung wird gespeichert …";
    try {
      const result = await postJson("/api/v1/actuator-visibility", {
        clientId: value.clientId,
        actuatorId: value.actuatorId,
        fieldId: value.fieldId,
        visibility: visibility.select.value,
      });
      valueSettingsFeedback.textContent = result.message;
      await refreshClient(value.clientId);
      await loadValueSettings(value.clientId, false);
    } catch (error) {
      feedback.textContent = `Speichern fehlgeschlagen: ${error.message}`;
      feedback.classList.add("is-error");
    } finally {
      submit.disabled = false;
    }
  });
  return form;
}

function createActuatorSettingEditor(value) {
  const form = createElement("form", "value-settings-row actuator-setting-editor");
  const name = createElement("div", "value-settings-name", value.valueLabel);
  const label = createElement("label", "", value.valueLabel);
  let control;
  let readValue;
  if (value.valueType === "enum" && Array.isArray(value.options)) {
    control = document.createElement("select");
    control.required = true;
    for (const option of value.options) {
      if (typeof option !== "string") continue;
      const optionElement = document.createElement("option");
      optionElement.value = option;
      optionElement.textContent = formatEnumOption(option);
      control.append(optionElement);
    }
    control.value = String(value.value ?? "");
    readValue = () => control.value;
  } else if (["integer", "int"].includes(value.valueType)) {
    control = document.createElement("input");
    control.type = "number";
    control.step = "1";
    if (Number.isInteger(value.min)) control.min = String(value.min);
    if (Number.isInteger(value.max)) control.max = String(value.max);
    control.value = Number.isInteger(value.value) ? String(value.value) : "";
    control.required = true;
    readValue = () => control.valueAsNumber;
  } else {
    return null;
  }
  label.append(control);
  name.append(
    createElement(
      "small",
      "",
      value.unit ? `${value.valueType} · ${value.unit}` : value.valueType,
    ),
  );
  const submit = createElement("button", "secondary-button", "Speichern");
  submit.type = "submit";
  const feedback = createElement("p", "value-settings-feedback");
  feedback.setAttribute("aria-live", "polite");
  form.append(name, label, submit, feedback);
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    const nextValue = readValue();
    if (
      typeof nextValue === "number" &&
      (!Number.isInteger(nextValue) ||
        (Number.isInteger(value.min) && nextValue < value.min) ||
        (Number.isInteger(value.max) && nextValue > value.max))
    ) {
      feedback.textContent = "Bitte einen gültigen Wert im erlaubten Bereich angeben.";
      feedback.classList.add("is-error");
      return;
    }
    submit.disabled = true;
    feedback.textContent = "Einstellung wird am Client gespeichert …";
    feedback.classList.remove("is-error");
    try {
      const result = await postJson(
        `/api/v1/clients/${encodeURIComponent(value.clientId)}/actuators/` +
          `${encodeURIComponent(value.actuatorId)}/settings/` +
          encodeURIComponent(value.fieldId),
        { value: nextValue },
      );
      feedback.textContent = result.message;
      await refreshClient(value.clientId);
      await loadValueSettings(value.clientId, false);
    } catch (error) {
      feedback.textContent = `Speichern fehlgeschlagen: ${error.message}`;
      feedback.classList.add("is-error");
    } finally {
      submit.disabled = false;
    }
  });
  return form;
}

function createScheduleRulesEditor(value) {
  const form = createElement("form", "schedule-rules-editor");
  form.append(
    createElement("h4", "", "Zeitregeln"),
    createElement(
      "p",
      "value-settings-group-title",
      "Wird im Hauptmodus Auto ausgewertet. Zeiten in Europe/Berlin; bei Überschneidungen gewinnt die letzte passende Regel. Auto-Regeln können die Standard-Nachlaufzeit überschreiben.",
    ),
  );
  const rulesList = createElement("div", "schedule-rule-list");
  const initialRules = Array.isArray(value.value) ? value.value : [];
  const addRuleButton = createElement(
    "button",
    "secondary-button",
    "Zeitregel hinzufügen",
  );
  addRuleButton.type = "button";
  const feedback = createElement("p", "value-settings-feedback");
  feedback.setAttribute("aria-live", "polite");
  const submit = createElement(
    "button",
    "primary-button",
    "Zeitregeln speichern",
  );
  submit.type = "submit";

  const updateAddButton = () => {
    [...rulesList.children].forEach((row, index) => {
      const legend = row.querySelector("legend");
      legend.textContent = `Zeitregel ${index + 1}`;
      row.querySelector('[data-action="move-up"]').disabled = index === 0;
      row.querySelector('[data-action="move-down"]').disabled =
        index === rulesList.children.length - 1;
    });
    addRuleButton.disabled = rulesList.children.length >= 8;
  };
  const appendRule = (rule = {}) => {
    const row = document.createElement("fieldset");
    row.className = "schedule-rule-row";
    row.append(
      createElement(
        "legend",
        "",
        `Zeitregel ${rulesList.children.length + 1}`,
      ),
    );

    const startLabel = createElement("label", "", "Von");
    const startTime = document.createElement("input");
    startTime.type = "time";
    startTime.required = true;
    startTime.dataset.field = "startTime";
    startTime.value = typeof rule.startTime === "string" ? rule.startTime : "";
    startLabel.append(startTime);

    const endLabel = createElement("label", "", "Bis");
    const endTime = document.createElement("input");
    endTime.type = "time";
    endTime.required = true;
    endTime.dataset.field = "endTime";
    endTime.value = typeof rule.endTime === "string" ? rule.endTime : "";
    endLabel.append(endTime);

    const modeLabel = createElement("label", "", "Betriebsmodus");
    const mode = document.createElement("select");
    mode.dataset.field = "operatingMode";
    for (const option of [
      { value: "on", label: "Ein" },
      { value: "off", label: "Aus" },
      { value: "auto", label: "Auto (Sensor)" },
    ]) {
      const optionElement = document.createElement("option");
      optionElement.value = option.value;
      optionElement.textContent = option.label;
      mode.append(optionElement);
    }
    mode.value = ["on", "off", "auto"].includes(rule.operatingMode)
      ? rule.operatingMode
      : "auto";
    modeLabel.append(mode);

    const durationLabel = createElement(
      "label",
      "schedule-rule-duration",
      "Nachlaufzeit (Minuten, optional)",
    );
    const duration = document.createElement("input");
    duration.type = "number";
    duration.min = 0;
    duration.max = 1440;
    duration.step = 1;
    duration.dataset.field = "runOnDurationMinutes";
    duration.value = Number.isInteger(rule.runOnDurationMinutes)
      ? String(rule.runOnDurationMinutes)
      : "";
    durationLabel.append(duration);
    const updateDurationVisibility = () => {
      durationLabel.hidden = mode.value !== "auto";
    };
    mode.addEventListener("change", updateDurationVisibility);
    updateDurationVisibility();

    const removeButton = createElement(
      "button",
      "secondary-button",
      "Entfernen",
    );
    removeButton.type = "button";
    removeButton.addEventListener("click", () => {
      row.remove();
      updateAddButton();
    });
    const moveRule = (offset) => {
      const rows = [...rulesList.children];
      const index = rows.indexOf(row);
      const target = rows[index + offset];
      if (!target) return;
      if (offset < 0) {
        rulesList.insertBefore(row, target);
      } else {
        rulesList.insertBefore(target, row);
      }
      updateAddButton();
    };
    const moveUpButton = createElement("button", "secondary-button", "↑");
    moveUpButton.type = "button";
    moveUpButton.title = "Regel nach oben verschieben";
    moveUpButton.setAttribute("aria-label", moveUpButton.title);
    moveUpButton.dataset.action = "move-up";
    moveUpButton.addEventListener("click", () => moveRule(-1));
    const moveDownButton = createElement("button", "secondary-button", "↓");
    moveDownButton.type = "button";
    moveDownButton.title = "Regel nach unten verschieben";
    moveDownButton.setAttribute("aria-label", moveDownButton.title);
    moveDownButton.dataset.action = "move-down";
    moveDownButton.addEventListener("click", () => moveRule(1));
    const actions = createElement("div", "schedule-rule-actions");
    actions.append(moveUpButton, moveDownButton, removeButton);
    row.append(
      startLabel,
      endLabel,
      modeLabel,
      durationLabel,
      actions,
    );
    rulesList.append(row);
    updateAddButton();
  };

  for (const rule of initialRules) {
    appendRule(rule && typeof rule === "object" ? rule : {});
  }
  addRuleButton.addEventListener("click", () => {
    appendRule({ operatingMode: "auto" });
  });
  form.append(rulesList, addRuleButton, submit, feedback);
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    const scheduleRules = [
      ...rulesList.querySelectorAll(".schedule-rule-row"),
    ].map((row) => {
      const rule = {
        startTime: row.querySelector('[data-field="startTime"]').value,
        endTime: row.querySelector('[data-field="endTime"]').value,
        operatingMode: row.querySelector('[data-field="operatingMode"]').value,
      };
      const duration = row.querySelector(
        '[data-field="runOnDurationMinutes"]',
      ).value;
      if (rule.operatingMode === "auto" && duration !== "") {
        rule.runOnDurationMinutes = Number(duration);
      }
      return rule;
    });
    if (
      scheduleRules.length > 8 ||
      scheduleRules.some(
        (rule) =>
          !/^(?:[01]\d|2[0-3]):[0-5]\d$/.test(rule.startTime) ||
          !/^(?:[01]\d|2[0-3]):[0-5]\d$/.test(rule.endTime) ||
          rule.startTime === rule.endTime ||
          (rule.runOnDurationMinutes !== undefined &&
            (!Number.isInteger(rule.runOnDurationMinutes) ||
              rule.runOnDurationMinutes < 0 ||
              rule.runOnDurationMinutes > 1440)),
      )
    ) {
      feedback.textContent =
        "Bitte höchstens acht gültige Zeitregeln und Nachlaufzeiten von 0 bis 1440 Minuten angeben.";
      feedback.classList.add("is-error");
      return;
    }
    submit.disabled = true;
    feedback.textContent = "Zeitregeln werden am Client gespeichert …";
    feedback.classList.remove("is-error");
    try {
      const clientPath = `/api/v1/clients/${encodeURIComponent(value.clientId)}`;
      const actuatorPath =
        `${clientPath}/actuators/${encodeURIComponent(value.actuatorId)}` +
        "/schedule-rules";
      const result = await postJson(actuatorPath, { scheduleRules });
      feedback.textContent = result.message;
      await refreshClient(value.clientId);
      await loadValueSettings(value.clientId, false);
    } catch (error) {
      feedback.textContent = `Speichern fehlgeschlagen: ${error.message}`;
      feedback.classList.add("is-error");
    } finally {
      submit.disabled = false;
    }
  });
  return form;
}

function renderActuatorSettings(values) {
  actuatorSettingsList.replaceChildren();
  if (values.length === 0) {
    actuatorSettingsList.append(
      createElement(
        "p",
        "client-list-message",
        "Noch keine Aktorwerte vom Client empfangen.",
      ),
    );
    return;
  }
  const groups = new Map();
  for (const value of values) {
    if (!groups.has(value.actuatorId)) {
      groups.set(value.actuatorId, {
        name: value.actuatorName,
        values: [],
      });
    }
    groups.get(value.actuatorId).values.push(value);
  }
  for (const group of groups.values()) {
    const section = createElement("section", "value-settings-group");
    section.append(createElement("h3", "", group.name));
    for (const value of group.values) {
      section.append(createActuatorVisibilityRow(value));
      if (value.fieldId === "scheduleRules" && value.valueType === "schedule") {
        section.append(createScheduleRulesEditor(value));
      } else {
        const editor = createActuatorSettingEditor(value);
        if (editor) section.append(editor);
      }
    }
    actuatorSettingsList.append(section);
  }
}

function renderClientSettings(client) {
  clientSettingsList.replaceChildren();
  clientSettingsList.append(createSettingsForm(client));
  certificateSettingsForm.replaceChildren(createCertificateForm(client));
}

async function loadValueSettings(clientId, showLoading = true) {
  if (showLoading) {
    valueSettingsFeedback.textContent = "";
    valueSettingsTitle.textContent = "Einstellungen";
    clientSettingsList.replaceChildren(
      createElement("p", "client-list-message", "Client-Einstellungen werden geladen …"),
    );
    certificateSettingsForm.replaceChildren(
      createElement("p", "client-list-message", "Zertifikatstatus wird geladen …"),
    );
    valueSettingsList.replaceChildren(
      createElement("p", "client-list-message", "Messwerte werden geladen …"),
    );
    actuatorSettingsList.replaceChildren(
      createElement("p", "client-list-message", "Aktorwerte werden geladen …"),
    );
  }
  try {
    const [settingsResponse, clientsResponse] = await Promise.all([
      fetch("/api/v1/value-settings", { cache: "no-store" }),
      fetch("/api/v1/clients", { cache: "no-store" }),
    ]);
    const [settings, clients] = await Promise.all([
      settingsResponse.json(),
      clientsResponse.json(),
    ]);
    if (!settingsResponse.ok) {
      throw new Error(settings.error || `HTTP ${settingsResponse.status}`);
    }
    if (!clientsResponse.ok) {
      throw new Error(clients.error || `HTTP ${clientsResponse.status}`);
    }
    const client = clients.clients.find((item) => item.id === clientId);
    if (!client) {
      throw new Error("Client ist nicht mehr verfügbar.");
    }
    valueSettingsTitle.textContent = `Einstellungen · ${client.hostname}`;
    renderClientSettings(client);
    renderValueSettings(
      settings.values.filter((value) => value.clientId === clientId),
    );
    renderActuatorSettings(
      (settings.actuators || []).filter(
        (value) => value.clientId === clientId,
      ),
    );
  } catch (error) {
    const message = `Einstellungen konnten nicht geladen werden: ${error.message}`;
    clientSettingsList.replaceChildren(
      createElement("p", "client-list-message is-error", message),
    );
    certificateSettingsForm.replaceChildren(
      createElement("p", "client-list-message is-error", message),
    );
    valueSettingsList.replaceChildren(
      createElement("p", "client-list-message is-error", message),
    );
    actuatorSettingsList.replaceChildren(
      createElement("p", "client-list-message is-error", message),
    );
  }
}

async function refreshDashboard() {
  refreshButton.disabled = true;
  try {
    const [securityResponse, clientsResponse] = await Promise.all([
      fetch("/api/v1/security", { cache: "no-store" }),
      fetch("/api/v1/clients", { cache: "no-store" }),
    ]);
    const security = await securityResponse.json();
    const clients = await clientsResponse.json();
    if (!securityResponse.ok) {
      throw new Error(security.error || `HTTP ${securityResponse.status}`);
    }
    if (!clientsResponse.ok) {
      throw new Error(clients.error || `HTTP ${clientsResponse.status}`);
    }
    updateRefreshTimer(security.unlocked);
    renderSecurity(security);
    discoveryMessage.hidden = !clients.discoveryError;
    discoveryMessage.textContent = clients.discoveryError
      ? `mDNS-Erkennung fehlgeschlagen: ${clients.discoveryError}`
      : "";
    const refreshStatuses =
      security.unlocked && lastDashboardUnlocked !== true;
    syncClientList(clients.clients, security.unlocked, refreshStatuses);
    lastDashboardUnlocked = security.unlocked;
  } catch (error) {
    discoveryMessage.hidden = false;
    discoveryMessage.textContent = `Dashboard konnte nicht geladen werden: ${error.message}`;
  } finally {
    refreshButton.disabled = false;
  }
}

refreshButton.addEventListener("click", refreshDashboard);
closeValueSettingsButton.addEventListener("click", () => {
  valueSettingsDialog.close();
});
refreshDashboard();
