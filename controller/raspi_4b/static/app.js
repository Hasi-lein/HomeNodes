const securityPanel = document.getElementById("security-panel");
const discoveryMessage = document.getElementById("discovery-message");
const clientList = document.getElementById("client-list");
const refreshButton = document.getElementById("refresh-clients");
const valueSettingsButton = document.getElementById("value-settings-button");
const valueSettingsDialog = document.getElementById("value-settings-dialog");
const valueSettingsList = document.getElementById("value-settings-list");
const valueSettingsFeedback = document.getElementById("value-settings-feedback");
const closeValueSettingsButton = document.getElementById("close-value-settings");
const clientCards = new Map();
let refreshTimer = null;
let emptyClientMessage = null;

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
    createElement("h4", "", "API-Zugangsdaten und Aktualisierung"),
    createElement(
      "p",
      "form-hint",
      "Die Werte werden nicht angezeigt. Das Speichern ändert nur die Zugangsdaten im Controller, nicht das Passwort auf dem ESP32.",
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
      configureClientTimer(client.id, Number(refreshInterval.value), true);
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
  if (visibleValues.length === 0) {
    container.append(
      createElement(
        "p",
        "client-list-message",
        "Keine sichtbaren Sensorwerte konfiguriert.",
      ),
    );
  } else {
    const grid = createElement("div", "sensor-value-grid");
    for (const value of visibleValues) {
      grid.append(createSensorValueCard(value));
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

function createValueGraph(history) {
  const values = (history || [])
    .map((entry) => graphNumber(entry.value))
    .filter((value) => value !== null);
  if (values.length === 0) {
    return createElement("p", "sensor-value-meta", "Warte auf Messpunkte für den Graphen.");
  }
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  svg.classList.add("sensor-value-graph");
  svg.setAttribute("viewBox", "0 0 400 120");
  svg.setAttribute("role", "img");
  svg.setAttribute("aria-label", "Messwertverlauf");
  const minimum = Math.min(...values);
  const maximum = Math.max(...values);
  const range = maximum - minimum || 1;
  const points = values.map((value, index) => {
    const x = values.length === 1 ? 394 : 6 + (index * 388) / (values.length - 1);
    const y = 110 - ((value - minimum) / range) * 100;
    return `${x},${y}`;
  });
  if (points.length === 1) {
    const point = document.createElementNS(
      "http://www.w3.org/2000/svg",
      "circle",
    );
    point.setAttribute("cx", "394");
    point.setAttribute("cy", points[0].split(",")[1]);
    point.setAttribute("r", "5");
    point.classList.add("graph-point");
    svg.append(point);
  } else {
    const line = document.createElementNS(
      "http://www.w3.org/2000/svg",
      "polyline",
    );
    line.setAttribute("points", points.join(" "));
    svg.append(line);
  }
  return svg;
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
      `${value.valueType || "Wert"} · ${value.visibility === "graph" ? `${(value.history || []).length}/${value.maxEntries} Einträge` : "Aktueller Wert"}`,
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
    card.append(createValueGraph(value.history));
  }
  return card;
}

function createClientCard(client, unlocked) {
  const card = createElement("article", "client-card");
  const heading = createElement("div", "client-heading");
  const identity = createElement("div", "client-identity");
  const title = createElement("h2", "", client.hostname);
  const address = createElement("p", "client-address");
  identity.append(title, address);
  const badge = createElement("span", "client-status");
  heading.append(identity, badge);
  const details = createElement("p", "service-details");
  const statusContainer = createElement("div", "client-status-content");
  const controls = createElement("div", "client-controls");
  card.append(heading, details, statusContainer, controls);
  const entry = {
    element: card,
    title,
    address,
    badge,
    details,
    statusContainer,
    controls,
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
  entry.badge.textContent = client.certificateUploaded
    ? "Zertifikat hinterlegt"
    : "Zertifikat fehlt";
  entry.badge.className = client.certificateUploaded
    ? "client-status status-configured"
    : "client-status";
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
    entry.controls.replaceChildren();
    if (unlocked) {
      entry.controls.append(createSettingsForm(client));
      entry.controls.append(createCertificateForm(client));
    }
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

function syncClientList(clients, unlocked) {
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
    if (entry) {
      updateClientCard(client, unlocked, false);
    } else {
      entry = createClientCard(client, unlocked);
    }
    if (!entry.element.isConnected) {
      clientList.append(entry.element);
      if (unlocked) {
        refreshClient(client.id);
      }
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
      { value: "delete", label: "Löschen" },
    ],
    value.visibility,
  );
  const maxEntriesLabel = createElement("label", "", "Max. Graph-Einträge");
  const maxEntries = document.createElement("input");
  maxEntries.type = "number";
  maxEntries.min = 10;
  maxEntries.max = 1000;
  maxEntries.step = 1;
  maxEntries.value = value.maxEntries || 100;
  maxEntries.required = true;
  maxEntriesLabel.append(maxEntries);
  const updateMaxEntriesVisibility = () => {
    maxEntriesLabel.hidden = visibility.select.value !== "graph";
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
      await loadValueSettings(false);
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

async function loadValueSettings(showLoading = true) {
  if (showLoading) {
    valueSettingsFeedback.textContent = "";
    valueSettingsList.replaceChildren(
      createElement("p", "client-list-message", "Messwerte werden geladen …"),
    );
  }
  try {
    const response = await fetch("/api/v1/value-settings", {
      cache: "no-store",
    });
    const result = await response.json();
    if (!response.ok) {
      throw new Error(result.error || `HTTP ${response.status}`);
    }
    renderValueSettings(result.values);
  } catch (error) {
    valueSettingsList.replaceChildren(
      createElement(
        "p",
        "client-list-message is-error",
        `Einstellungen konnten nicht geladen werden: ${error.message}`,
      ),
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
    valueSettingsButton.hidden = !security.unlocked;
    discoveryMessage.hidden = !clients.discoveryError;
    discoveryMessage.textContent = clients.discoveryError
      ? `mDNS-Erkennung fehlgeschlagen: ${clients.discoveryError}`
      : "";
    syncClientList(clients.clients, security.unlocked);
  } catch (error) {
    discoveryMessage.hidden = false;
    discoveryMessage.textContent = `Dashboard konnte nicht geladen werden: ${error.message}`;
  } finally {
    refreshButton.disabled = false;
  }
}

refreshButton.addEventListener("click", refreshDashboard);
valueSettingsButton.addEventListener("click", () => {
  valueSettingsDialog.showModal();
  loadValueSettings();
});
closeValueSettingsButton.addEventListener("click", () => {
  valueSettingsDialog.close();
});
refreshDashboard();
