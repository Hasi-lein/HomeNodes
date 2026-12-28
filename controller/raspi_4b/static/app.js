const securityPanel = document.getElementById("security-panel");
const discoveryMessage = document.getElementById("discovery-message");
const clientList = document.getElementById("client-list");
const refreshButton = document.getElementById("refresh-clients");
let refreshTimer = null;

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
  let apiUser;
  let apiPassword;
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
    apiUser = addField(
      form,
      "Gemeinsamer API-Benutzer für alle Clients",
      "apiUser",
      "text",
      "off",
    );
    apiPassword = addField(
      form,
      "Gemeinsames API-Passwort für alle Clients",
      "apiPassword",
      "password",
      "off",
    );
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
      payload.apiUser = apiUser.value;
      payload.apiPassword = apiPassword.value;
    }
    try {
      const result = await postJson("/api/v1/security/unlock", payload);
      if (setupToken) setupToken.value = "";
      passphrase.value = "";
      if (confirmation) confirmation.value = "";
      if (apiUser) apiUser.value = "";
      if (apiPassword) apiPassword.value = "";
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

function createCredentialsForm() {
  const form = createElement("form", "security-form credentials-form");
  form.append(
    createElement("h3", "", "Gemeinsame API-Zugangsdaten ändern"),
    createElement(
      "p",
      "form-hint",
      "Die gespeicherten Werte werden nicht angezeigt. Beide Felder müssen neu ausgefüllt werden.",
    ),
  );
  const apiUser = addField(
    form,
    "API-Benutzer",
    "apiUser",
    "text",
    "off",
  );
  const apiPassword = addField(
    form,
    "API-Passwort",
    "apiPassword",
    "password",
    "off",
  );
  const submit = createElement("button", "secondary-button", "Zugangsdaten speichern");
  submit.type = "submit";
  form.append(submit);
  const feedback = addFormFeedback(form);
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    submit.disabled = true;
    feedback.textContent = "Verschlüsselt speichern …";
    feedback.classList.remove("is-error");
    try {
      const result = await postJson("/api/v1/security/credentials", {
        apiUser: apiUser.value,
        apiPassword: apiPassword.value,
      });
      apiUser.value = "";
      apiPassword.value = "";
      feedback.textContent = result.message;
    } catch (error) {
      feedback.textContent = `Speichern fehlgeschlagen: ${error.message}`;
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
        `Ersteinrichtung: Lege eine Master-Passphrase mit mindestens ${security.minimumPassphraseLength} Zeichen sowie die gemeinsamen API-Zugangsdaten fest. Die Passphrase wird nicht gespeichert.`,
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
    "Der Schlüssel liegt nur im Speicher dieses Prozesses. Statusantworten werden ebenfalls verschlüsselt gespeichert.",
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
  securityPanel.append(description, actions, createCredentialsForm());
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
      await refreshDashboard();
    } catch (error) {
      feedback.textContent = `Upload fehlgeschlagen: ${error.message}`;
      feedback.classList.add("is-error");
    } finally {
      submit.disabled = false;
    }
  });
  return form;
}

function createClientCard(client, unlocked) {
  const card = createElement("article", "client-card");
  const heading = createElement("div", "client-heading");
  const identity = createElement("div", "client-identity");
  identity.append(
    createElement("h3", "", client.hostname),
    createElement(
      "p",
      "client-address",
      (client.addresses || []).join(", ") || "IP-Adresse unbekannt",
    ),
  );
  const status = createElement(
    "span",
    client.certificateUploaded
      ? "client-status status-configured"
      : "client-status",
    client.certificateUploaded ? "Zertifikat hinterlegt" : "Zertifikat fehlt",
  );
  heading.append(identity, status);
  card.append(heading);
  card.append(
    createElement("p", "service-details", `HTTPS-Dienst · Port ${client.port}`),
  );

  if (unlocked) {
    if (client.certificateUploaded) {
      const statusResult = client.status;
      if (statusResult && statusResult.data) {
        const response = createElement("pre", "status-response");
        response.textContent = JSON.stringify(statusResult.data, null, 2);
        card.append(response);
        card.append(
          createElement(
            "p",
            "status-time",
            statusResult.lastSuccessAt
              ? `Letzte erfolgreiche Abfrage: ${statusResult.lastSuccessAt}`
              : "",
          ),
        );
      } else {
        card.append(
          createElement(
            "p",
            "client-list-message",
            "Warte auf die erste Statusantwort …",
          ),
        );
      }
      if (statusResult && statusResult.lastError) {
        card.append(
          createElement(
            "p",
            "is-error status-error",
            `Letzter Fehler (${statusResult.lastAttemptAt || "unbekannt"}): ${statusResult.lastError}`,
          ),
        );
      }
    }
    card.append(createCertificateForm(client));
  } else {
    card.append(
      createElement(
        "p",
        "form-hint",
        "Controller entsperren, um Statusabfragen zu starten und Zertifikate zu verwalten.",
      ),
    );
  }
  return card;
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
    clientList.replaceChildren();
    if (clients.clients.length === 0) {
      clientList.append(
        createElement(
          "p",
          "client-list-message",
          "Noch keine HTTPS-Clients per mDNS gefunden. Geräte müssen im selben lokalen Netz sein und ihren HTTPS-Dienst per mDNS ankündigen.",
        ),
      );
      return;
    }
    for (const client of clients.clients) {
      clientList.append(createClientCard(client, security.unlocked));
    }
  } catch (error) {
    clientList.replaceChildren(
      createElement(
        "p",
        "client-list-message is-error",
        `Dashboard konnte nicht geladen werden: ${error.message}`,
      ),
    );
  } finally {
    refreshButton.disabled = false;
  }
}

refreshButton.addEventListener("click", refreshDashboard);
refreshDashboard();
