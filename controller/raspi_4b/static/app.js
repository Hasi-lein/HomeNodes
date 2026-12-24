const clientList = document.getElementById("client-list");
const discoveryMessage = document.getElementById("discovery-message");
const refreshButton = document.getElementById("refresh-clients");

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

function createClientCard(client) {
  const card = createElement("article", "client-card");
  const heading = createElement("div", "client-heading");
  const identity = createElement("div", "client-identity");
  identity.append(
    createElement("h2", "", client.hostname),
    createElement("p", "client-address", (client.addresses || []).join(", ") || "IP-Adresse unbekannt"),
  );
  const status = createElement(
    "span",
    client.certificateUploaded ? "client-status status-configured" : "client-status",
    client.certificateUploaded ? "Zertifikat hinterlegt" : "Noch nicht eingerichtet",
  );
  heading.append(identity, status);
  card.append(heading);

  const service = createElement(
    "p",
    "service-details",
    `HTTPS-Dienst · Port ${client.port}`,
  );
  card.append(service);

  const form = createElement("form", "certificate-form");
  const fileLabel = createElement("label", "field-label", "Öffentliches Serverzertifikat (PEM)");
  const fileInput = document.createElement("input");
  fileInput.type = "file";
  fileInput.accept = ".pem,.crt,application/x-pem-file";
  fileInput.required = true;
  fileLabel.append(fileInput);

  const passwordLabel = createElement("label", "field-label", "Upload-Passwort");
  const passwordInput = document.createElement("input");
  passwordInput.type = "password";
  passwordInput.autocomplete = "current-password";
  passwordInput.required = true;
  passwordLabel.append(passwordInput);

  const submit = createElement("button", "action-button", "Zertifikat speichern");
  submit.type = "submit";
  const feedback = createElement("p", "form-feedback");
  feedback.setAttribute("aria-live", "polite");
  form.append(fileLabel, passwordLabel, submit, feedback);
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    const file = fileInput.files && fileInput.files[0];
    if (!file) {
      return;
    }
    submit.disabled = true;
    feedback.textContent = "Zertifikat wird geprüft und gespeichert …";
    feedback.classList.remove("is-error");
    try {
      const authorization = btoa(`controller:${passwordInput.value}`);
      const response = await fetch(
        `/api/v1/clients/${encodeURIComponent(client.id)}/certificate`,
        {
          method: "POST",
          headers: { Authorization: `Basic ${authorization}` },
          body: (() => {
            const data = new FormData();
            data.append("certificate", file, file.name);
            return data;
          })(),
        },
      );
      const result = await response.json();
      if (!response.ok) {
        throw new Error(result.error || `HTTP ${response.status}`);
      }
      passwordInput.value = "";
      feedback.textContent = result.message;
      await loadClients();
    } catch (error) {
      feedback.textContent = `Upload fehlgeschlagen: ${error.message}`;
      feedback.classList.add("is-error");
    } finally {
      submit.disabled = false;
    }
  });
  card.append(form);
  return card;
}

async function loadClients() {
  refreshButton.disabled = true;
  try {
    const response = await fetch("/api/v1/clients", { cache: "no-store" });
    const result = await response.json();
    if (!response.ok) {
      throw new Error(result.error || `HTTP ${response.status}`);
    }
    clientList.replaceChildren();
    discoveryMessage.hidden = !result.discoveryError;
    discoveryMessage.textContent = result.discoveryError
      ? `mDNS-Erkennung fehlgeschlagen: ${result.discoveryError}`
      : "";
    if (result.clients.length === 0) {
      clientList.append(
        createElement(
          "p",
          "client-list-message",
          "Noch keine HTTPS-Clients per mDNS gefunden. Geräte müssen im selben lokalen Netz sein und ihren HTTPS-Dienst per mDNS ankündigen.",
        ),
      );
      return;
    }
    for (const client of result.clients) {
      clientList.append(createClientCard(client));
    }
  } catch (error) {
    clientList.replaceChildren(
      createElement("p", "client-list-message is-error", `Clientliste konnte nicht geladen werden: ${error.message}`),
    );
  } finally {
    refreshButton.disabled = false;
  }
}

refreshButton.addEventListener("click", loadClients);
loadClients();
