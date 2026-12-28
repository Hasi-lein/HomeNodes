const securityPanel = document.getElementById("security-panel");
const discoveryMessage = document.getElementById("discovery-message");
const clientList = document.getElementById("client-list");
const refreshButton = document.getElementById("refresh-clients");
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
  if (status && status.data) {
    const response = createElement("pre", "status-response");
    response.textContent = JSON.stringify(status.data, null, 2);
    container.append(
      response,
      createElement(
        "p",
        "status-time",
        status.lastSuccessAt
          ? `Letzte erfolgreiche Abfrage: ${status.lastSuccessAt}`
          : "",
      ),
    );
  } else {
    container.append(
      createElement(
        "p",
        "client-list-message",
        "Warte auf die erste Statusantwort …",
      ),
    );
  }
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
    }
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
    syncClientList(clients.clients, security.unlocked);
  } catch (error) {
    discoveryMessage.hidden = false;
    discoveryMessage.textContent = `Dashboard konnte nicht geladen werden: ${error.message}`;
  } finally {
    refreshButton.disabled = false;
  }
}

refreshButton.addEventListener("click", refreshDashboard);
refreshDashboard();
