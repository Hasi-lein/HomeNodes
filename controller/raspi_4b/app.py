from __future__ import annotations

import hmac
import logging
import os
import re
import secrets
import ssl
import tempfile
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Protocol
from urllib.parse import urlsplit

from flask import Flask, jsonify, render_template, request, session
from waitress import serve

from client_discovery import CLIENT_ID_PATTERN, MdnsClientDiscovery
from credential_store import (
    DEFAULT_REFRESH_INTERVAL_SECONDS,
    DEFAULT_VALUE_GRAPH_ENTRIES,
    DEFAULT_VALUE_WIDTH_PERCENT,
    EncryptedStateError,
    EncryptedStateStore,
    InvalidPassphrase,
    MAX_VALUE_GRAPH_ENTRIES,
    MIN_VALUE_GRAPH_ENTRIES,
    MIN_PASSPHRASE_LENGTH,
    VALUE_WIDTH_OPTIONS,
)
from device_client import (
    ActuatorSettingWriter,
    DeviceApiError,
    ScheduleWriter,
    read_client_status,
    validate_schedule_rules,
    write_client_actuator_setting,
    write_client_schedule,
)
from status_service import ClientStatusService, StatusReader


LOG = logging.getLogger("homenodes.raspi_4b")
MAX_CERTIFICATE_BYTES = 64 * 1024
PRIVATE_KEY_MARKER = re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----")
MAX_FAILED_UNLOCKS = 5
UNLOCK_LOCKOUT_SECONDS = 30


class Discovery(Protocol):
    def snapshot(self) -> dict[str, dict[str, object]]: ...


def create_app(
    discovery: Discovery | None = None,
    certificate_directory: str | Path | None = None,
    state_file: str | Path | None = None,
    status_reader: StatusReader = read_client_status,
    schedule_writer: ScheduleWriter = write_client_schedule,
    actuator_setting_writer: ActuatorSettingWriter = write_client_actuator_setting,
) -> Flask:
    app = Flask(__name__)
    app.secret_key = secrets.token_bytes(32)
    app.config.update(
        MAX_CONTENT_LENGTH=2 * MAX_CERTIFICATE_BYTES,
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SECURE=True,
        SESSION_COOKIE_SAMESITE="Strict",
    )
    certificate_path = Path(
        certificate_directory
        or os.environ.get("CERTIFICATE_DIR", "/certs/clients")
    )
    encrypted_state = EncryptedStateStore(
        state_file or os.environ.get(
            "STATE_FILE", "/data/controller-state.enc"
        )
    )
    status_service = ClientStatusService(
        discovery=discovery,
        certificate_directory=certificate_path,
        state_store=encrypted_state,
        status_reader=status_reader,
    )
    app.extensions["mdns_discovery"] = discovery
    app.extensions["certificate_directory"] = certificate_path
    app.extensions["credential_store"] = encrypted_state
    app.extensions["status_service"] = status_service
    app.extensions["schedule_writer"] = schedule_writer
    app.extensions["actuator_setting_writer"] = actuator_setting_writer
    app.extensions["discovery_error"] = None
    app.extensions["unlock_token"] = None
    app.extensions["unlock_attempt_lock"] = threading.Lock()
    app.extensions["unlock_failures"] = 0
    app.extensions["unlock_blocked_until"] = 0.0
    setup_token = (
        secrets.token_urlsafe(32)
        if not encrypted_state.is_initialized
        else None
    )
    app.extensions["setup_token"] = setup_token

    @app.get("/")
    def dashboard():
        return render_template("index.html")

    @app.get("/api/v1/security")
    def security_status():
        return jsonify(
            {
                "initialized": encrypted_state.is_initialized,
                "unlocked": _has_unlock_session(app),
                "serviceActive": status_service.is_running,
                "minimumPassphraseLength": MIN_PASSPHRASE_LENGTH,
                "discoveryError": app.extensions["discovery_error"],
            }
        )

    @app.get("/api/v1/clients/<client_id>")
    def client_detail(client_id: str):
        discovery_instance = app.extensions["mdns_discovery"]
        discovered = (
            discovery_instance.snapshot()
            if discovery_instance is not None
            else {}
        )
        if (
            not CLIENT_ID_PATTERN.fullmatch(client_id)
            or client_id not in discovered
        ):
            return jsonify({"error": "Unknown or currently undiscovered client"}), 404
        has_session = _has_unlock_session(app)
        if has_session:
            encrypted_state.ensure_clients([client_id])
        statuses = encrypted_state.statuses() if has_session else {}
        return jsonify(
            {
                "client": client_payload(
                    client_id,
                    discovered[client_id],
                    has_session,
                    include_history=True,
                    statuses=statuses,
                ),
                "unlocked": has_session,
            }
        )

    @app.post("/api/v1/security/unlock")
    def unlock():
        if not _same_origin_https_request():
            return jsonify({"error": "Same-origin HTTPS request required"}), 403
        payload = _json_object()
        if payload is None:
            return jsonify({"error": "Content-Type must be application/json"}), 415

        if encrypted_state.is_initialized:
            retry_after = _unlock_retry_after(app)
            if retry_after > 0:
                response = jsonify({"error": "Zu viele Fehlversuche; bitte warten."})
                response.headers["Retry-After"] = str(retry_after)
                return response, 429
            if set(payload) != {"masterPassphrase"}:
                return jsonify({"error": "Provide only masterPassphrase"}), 400
            try:
                encrypted_state.unlock(payload["masterPassphrase"])
            except InvalidPassphrase as error:
                _record_failed_unlock(app)
                return jsonify({"error": str(error)}), 401
            except EncryptedStateError as error:
                LOG.error("Could not unlock controller state: %s", error)
                return jsonify({"error": "Encrypted controller data is invalid"}), 500
            except (OSError, TypeError, ValueError) as error:
                LOG.error("Could not read controller state: %s", error)
                return jsonify({"error": "Could not read encrypted controller data"}), 500
            _reset_unlock_failures(app)
        else:
            required_fields = {
                "setupToken",
                "masterPassphrase",
                "confirmMasterPassphrase",
            }
            if set(payload) != required_fields:
                return jsonify(
                    {"error": "Provide setup token and master passphrase"}
                ), 400
            expected_setup_token = app.extensions["setup_token"]
            provided_setup_token = payload["setupToken"]
            if (
                not isinstance(expected_setup_token, str)
                or not isinstance(provided_setup_token, str)
                or not hmac.compare_digest(
                    provided_setup_token.encode("utf-8"),
                    expected_setup_token.encode("utf-8"),
                )
            ):
                return jsonify({"error": "Invalid one-time setup token"}), 401
            passphrase = payload["masterPassphrase"]
            if passphrase != payload["confirmMasterPassphrase"]:
                return jsonify({"error": "Master-Passphrasen stimmen nicht überein"}), 400
            try:
                encrypted_state.initialize(
                    passphrase,
                )
                app.extensions["setup_token"] = None
            except FileExistsError:
                return jsonify(
                    {"error": "Controller state was initialized concurrently"}
                ), 409
            except (OSError, TypeError, ValueError) as error:
                return jsonify({"error": str(error)}), 400

        try:
            status_service.start()
        except (OSError, RuntimeError, ValueError) as error:
            encrypted_state.lock()
            LOG.exception("Could not start client status service")
            return jsonify({"error": f"Could not start status service: {error}"}), 500

        token = secrets.token_urlsafe(32)
        app.extensions["unlock_token"] = token
        session.clear()
        session["unlockToken"] = token
        LOG.info("Controller unlocked; status polling is active")
        return jsonify(
            {
                "unlocked": True,
                "serviceActive": True,
                "message": "Controller entsperrt; Statusabfragen sind aktiv.",
            }
        )

    @app.post("/api/v1/security/lock")
    def lock():
        if not _same_origin_https_request():
            return jsonify({"error": "Same-origin HTTPS request required"}), 403
        if not _has_unlock_session(app):
            return jsonify({"error": "Controller is locked"}), 423
        try:
            status_service.stop()
        except RuntimeError as error:
            LOG.error("Could not stop client status service: %s", error)
            return jsonify({"error": "Could not safely stop status service"}), 500
        encrypted_state.lock()
        app.extensions["unlock_token"] = None
        session.clear()
        LOG.info("Controller locked")
        return jsonify({"unlocked": False, "serviceActive": False})

    @app.post("/api/v1/clients/<client_id>/settings")
    def update_client_settings(client_id: str):
        if not _same_origin_https_request():
            return jsonify({"error": "Same-origin HTTPS request required"}), 403
        if not _has_unlock_session(app):
            return jsonify({"error": "Unlock the controller first"}), 423
        discovery_instance = app.extensions["mdns_discovery"]
        discovered = (
            discovery_instance.snapshot()
            if discovery_instance is not None
            else {}
        )
        if (
            not CLIENT_ID_PATTERN.fullmatch(client_id)
            or client_id not in discovered
        ):
            return jsonify({"error": "Unknown or currently undiscovered client"}), 404
        payload = _json_object()
        if payload is None:
            return jsonify({"error": "Content-Type must be application/json"}), 415
        allowed_fields = {
            "apiUser",
            "apiPassword",
            "refreshIntervalSeconds",
        }
        if (
            "refreshIntervalSeconds" not in payload
            or not set(payload).issubset(allowed_fields)
        ):
            return jsonify(
                {
                    "error": (
                        "Provide refreshIntervalSeconds and optionally both "
                        "apiUser and apiPassword"
                    )
                }
            ), 400
        if ("apiUser" in payload) != ("apiPassword" in payload):
            return jsonify(
                {"error": "Provide both apiUser and apiPassword together"}
            ), 400
        try:
            encrypted_state.update_client_settings(
                client_id,
                payload.get("apiUser"),
                payload.get("apiPassword"),
                payload["refreshIntervalSeconds"],
            )
        except (OSError, TypeError, ValueError) as error:
            LOG.error(
                "Could not update encrypted settings for %s: %s",
                client_id,
                error,
            )
            return jsonify({"error": str(error)}), 400
        return jsonify(
            {
                "message": (
                    "Aktualisierungsintervall gespeichert; API-Zugangsdaten "
                    "unverändert."
                    if payload.get("apiUser") in (None, "")
                    and payload.get("apiPassword") in (None, "")
                    else "Client-Zugangsdaten und Aktualisierungsintervall "
                    "verschlüsselt gespeichert."
                )
            }
        )

    def sensor_value_entries(
        client_id: str,
        status_data: object,
        include_history: bool,
    ) -> list[dict[str, object]]:
        configured = {
            (item["sensorId"], item["valueName"]): item
            for item in encrypted_state.configured_value_settings(client_id)
        }
        entries: list[dict[str, object]] = []
        seen: set[tuple[str, str]] = set()
        sensors = status_data.get("sensors") if isinstance(status_data, dict) else None
        if isinstance(sensors, list):
            for sensor in sensors:
                if not isinstance(sensor, dict):
                    continue
                sensor_id = sensor.get("id")
                sensor_values = sensor.get("values")
                if not isinstance(sensor_id, str) or not isinstance(sensor_values, list):
                    continue
                for value in sensor_values:
                    if not isinstance(value, dict):
                        continue
                    value_name = value.get("name")
                    if not isinstance(value_name, str):
                        continue
                    key = (sensor_id, value_name)
                    seen.add(key)
                    settings = encrypted_state.value_settings(
                        client_id,
                        sensor_id,
                        value_name,
                    )
                    saved_settings = configured.get(key, {})
                    supplied_type = value.get("type")
                    value_type = (
                        supplied_type
                        if isinstance(supplied_type, str)
                        else saved_settings.get("valueType", "unknown")
                    )
                    mode = settings["visibility"]
                    entries.append(
                        {
                            **settings,
                            "clientId": client_id,
                            "sensorId": sensor_id,
                            "sensorName": sensor.get("name")
                            or saved_settings.get("sensorName", sensor_id),
                            "valueName": value_name,
                            "valueType": value_type,
                            "value": value.get("value"),
                            "missing": (
                                "value" not in value or value.get("value") is None
                            ),
                            "history": (
                                encrypted_state.value_history(
                                    client_id,
                                    sensor_id,
                                    value_name,
                                )
                                if include_history and mode in ("graph", "table")
                                else []
                            ),
                        }
                    )
        for key, settings in configured.items():
            if key in seen:
                continue
            sensor_id, value_name = key
            visibility = settings.get("visibility", "on")
            entries.append(
                {
                    "clientId": client_id,
                    "sensorId": sensor_id,
                    "sensorName": settings.get("sensorName", sensor_id),
                    "valueName": value_name,
                    "valueType": settings.get("valueType", "unknown"),
                    "value": None,
                    "missing": True,
                    "visibility": visibility,
                    "maxEntries": settings.get(
                        "maxEntries", DEFAULT_VALUE_GRAPH_ENTRIES
                    ),
                    "widthPercent": settings.get(
                        "widthPercent", DEFAULT_VALUE_WIDTH_PERCENT
                    ),
                    "history": (
                        encrypted_state.value_history(
                            client_id,
                            sensor_id,
                            value_name,
                        )
                        if include_history and visibility in ("graph", "table")
                        else []
                    ),
                }
            )
        return entries

    def actuator_value_entries(
        client_id: str,
        status_data: object,
    ) -> list[dict[str, object]]:
        actuators = (
            status_data.get("actuators")
            if isinstance(status_data, dict)
            else None
        )
        if not isinstance(actuators, list):
            return []
        entries: list[dict[str, object]] = []
        for actuator in actuators:
            if not isinstance(actuator, dict):
                continue
            actuator_id = actuator.get("id")
            if not isinstance(actuator_id, str) or not actuator_id:
                continue
            actuator_name = actuator.get("name")
            if not isinstance(actuator_name, str) or not actuator_name:
                actuator_name = actuator_id
            fields: list[dict[str, object]] = []
            state = actuator.get("state")
            if isinstance(state, dict):
                fields.append(
                    {
                        "id": "state",
                        "name": "Zustand",
                        "type": state.get("type", "unknown"),
                        "value": state.get("value"),
                    }
                )
            settings = actuator.get("settings")
            if isinstance(settings, list):
                fields.extend(
                    setting
                    for setting in settings
                    if isinstance(setting, dict)
                )
            for field in fields:
                field_id = field.get("id")
                if not isinstance(field_id, str) or not field_id:
                    continue
                field_name = field.get("name")
                if not isinstance(field_name, str) or not field_name:
                    field_name = field_id
                entries.append(
                    {
                        "clientId": client_id,
                        "entityType": "actuator",
                        "actuatorId": actuator_id,
                        "actuatorName": actuator_name,
                        "fieldId": field_id,
                        "valueLabel": field_name,
                        "valueType": field.get("type", "unknown"),
                        "value": field.get("value"),
                        "options": field.get("options", []),
                        "min": field.get("min"),
                        "max": field.get("max"),
                        "unit": field.get("unit"),
                        "missing": "value" not in field or field.get("value") is None,
                        "visibility": encrypted_state.actuator_visibility(
                            client_id,
                            actuator_id,
                            field_id,
                        ),
                    }
                )
        return entries

    def client_payload(
        client_id: str,
        details: dict[str, object],
        unlocked: bool,
        include_history: bool = False,
        statuses: dict[str, dict[str, object]] | None = None,
    ):
        certificate_directory: Path = app.extensions["certificate_directory"]
        settings = (
            encrypted_state.client_settings(client_id)
            if unlocked
            else {
                "credentialConfigured": False,
                "refreshIntervalSeconds": DEFAULT_REFRESH_INTERVAL_SECONDS,
            }
        )
        status_data = (
            (statuses if statuses is not None else encrypted_state.statuses()).get(
                client_id
            )
            if unlocked
            else None
        )
        status_body = (
            status_data.get("data")
            if isinstance(status_data, dict)
            else None
        )
        return {
            **details,
            "certificateUploaded": (
                certificate_directory / f"{client_id}.pem"
            ).is_file(),
            **settings,
            "status": status_data,
            "sensorValues": (
                sensor_value_entries(
                    client_id,
                    status_body,
                    include_history,
                )
                if unlocked
                else []
            ),
            "actuatorValues": (
                actuator_value_entries(client_id, status_body)
                if unlocked
                else []
            ),
        }

    @app.get("/api/v1/clients")
    def clients():
        discovery_instance = app.extensions["mdns_discovery"]
        discovered = (
            discovery_instance.snapshot()
            if discovery_instance is not None
            else {}
        )
        has_session = _has_unlock_session(app)
        statuses = encrypted_state.statuses() if has_session else {}
        if has_session:
            encrypted_state.ensure_clients(
                [
                    client_id
                    for client_id in discovered
                    if isinstance(client_id, str)
                    and CLIENT_ID_PATTERN.fullmatch(client_id)
                ]
            )
        result = [
            client_payload(
                client_id,
                details,
                has_session,
                statuses=statuses,
            )
            for client_id, details in sorted(discovered.items())
            if isinstance(client_id, str)
            and CLIENT_ID_PATTERN.fullmatch(client_id)
        ]
        return jsonify(
            {
                "clients": result,
                "discoveryError": app.extensions["discovery_error"],
                "serviceActive": status_service.is_running,
                "unlocked": has_session,
            }
        )

    @app.get("/api/v1/value-settings")
    def value_settings():
        if not _has_unlock_session(app):
            return jsonify({"error": "Unlock the controller first"}), 423
        statuses = encrypted_state.statuses()
        configured = encrypted_state.configured_value_settings()
        client_ids = set(statuses)
        client_ids.update(item["clientId"] for item in configured)
        discovery_instance = app.extensions["mdns_discovery"]
        discovered = (
            discovery_instance.snapshot()
            if discovery_instance is not None
            else {}
        )
        client_ids.update(
            client_id
            for client_id in discovered
            if isinstance(client_id, str)
            and CLIENT_ID_PATTERN.fullmatch(client_id)
        )
        values = []
        actuator_values = []
        for client_id in sorted(client_ids):
            status_entry = statuses.get(client_id, {})
            status_data = (
                status_entry.get("data")
                if isinstance(status_entry, dict)
                else None
            )
            details = discovered.get(client_id, {})
            client_name = (
                details.get("hostname")
                if isinstance(details, dict)
                else None
            ) or client_id
            values.extend(
                {
                    **entry,
                    "clientName": client_name,
                }
                for entry in sensor_value_entries(
                    client_id,
                    status_data,
                    include_history=True,
                )
            )
            actuator_values.extend(
                actuator_value_entries(client_id, status_data)
            )
        values.sort(
            key=lambda item: (
                item["clientName"],
                item["sensorName"],
                item["valueName"],
            )
        )
        return jsonify(
            {
                "values": values,
                "actuators": actuator_values,
                "minimumEntries": MIN_VALUE_GRAPH_ENTRIES,
                "maximumEntries": MAX_VALUE_GRAPH_ENTRIES,
                "widthOptions": VALUE_WIDTH_OPTIONS,
            }
        )

    @app.post("/api/v1/value-settings")
    def update_value_settings():
        if not _same_origin_https_request():
            return jsonify({"error": "Same-origin HTTPS request required"}), 403
        if not _has_unlock_session(app):
            return jsonify({"error": "Unlock the controller first"}), 423
        payload = _json_object()
        if payload is None:
            return jsonify({"error": "Content-Type must be application/json"}), 415
        required_fields = {
            "clientId",
            "sensorId",
            "sensorName",
            "valueName",
            "valueType",
            "visibility",
            "maxEntries",
            "widthPercent",
        }
        if set(payload) != required_fields:
            return jsonify({"error": "Invalid value settings fields"}), 400
        client_id = payload["clientId"]
        if (
            not isinstance(client_id, str)
            or not CLIENT_ID_PATTERN.fullmatch(client_id)
        ):
            return jsonify({"error": "Invalid client ID"}), 400
        try:
            visibility = encrypted_state.update_value_settings(
                client_id,
                payload["sensorId"],
                payload["sensorName"],
                payload["valueName"],
                payload["valueType"],
                payload["visibility"],
                payload["maxEntries"],
                payload["widthPercent"],
            )
        except (OSError, TypeError, ValueError) as error:
            LOG.error(
                "Could not update value settings for %s: %s",
                client_id,
                error,
            )
            return jsonify({"error": str(error)}), 400
        return jsonify(
            {
                "visibility": visibility,
                "message": (
                    "Messwert-Historie gelöscht; Anzeige steht auf Aus."
                    if payload["visibility"] == "delete"
                    else "Messwert-Einstellungen gespeichert."
                ),
            }
        )

    @app.post("/api/v1/actuator-visibility")
    def update_actuator_visibility():
        if not _same_origin_https_request():
            return jsonify({"error": "Same-origin HTTPS request required"}), 403
        if not _has_unlock_session(app):
            return jsonify({"error": "Unlock the controller first"}), 423
        payload = _json_object()
        if payload is None:
            return jsonify({"error": "Content-Type must be application/json"}), 415
        if set(payload) != {
            "clientId",
            "actuatorId",
            "fieldId",
            "visibility",
        }:
            return jsonify({"error": "Invalid actuator visibility fields"}), 400
        client_id = payload["clientId"]
        if (
            not isinstance(client_id, str)
            or not CLIENT_ID_PATTERN.fullmatch(client_id)
        ):
            return jsonify({"error": "Invalid client ID"}), 400
        try:
            encrypted_state.update_actuator_visibility(
                client_id,
                payload["actuatorId"],
                payload["fieldId"],
                payload["visibility"],
            )
        except (OSError, TypeError, ValueError) as error:
            LOG.error(
                "Could not update actuator visibility for %s: %s",
                client_id,
                error,
            )
            return jsonify({"error": str(error)}), 400
        return jsonify(
            {"message": "Aktor-Anzeigeeinstellung gespeichert."}
        )

    @app.post(
        "/api/v1/clients/<client_id>/actuators/<actuator_id>/schedule-rules"
    )
    def update_schedule_rules(client_id: str, actuator_id: str):
        if not _same_origin_https_request():
            return jsonify({"error": "Same-origin HTTPS request required"}), 403
        if not _has_unlock_session(app):
            return jsonify({"error": "Unlock the controller first"}), 423
        discovery_instance = app.extensions["mdns_discovery"]
        discovered = (
            discovery_instance.snapshot()
            if discovery_instance is not None
            else {}
        )
        if (
            not CLIENT_ID_PATTERN.fullmatch(client_id)
            or client_id not in discovered
        ):
            return jsonify({"error": "Unknown or currently undiscovered client"}), 404
        if not isinstance(actuator_id, str) or not actuator_id:
            return jsonify({"error": "Invalid actuator ID"}), 400
        payload = _json_object()
        if payload is None:
            return jsonify({"error": "Content-Type must be application/json"}), 415
        if set(payload) != {"scheduleRules"}:
            return jsonify({"error": "Provide only scheduleRules"}), 400
        try:
            schedule_rules = validate_schedule_rules(payload["scheduleRules"])
        except ValueError as error:
            return jsonify({"error": str(error)}), 400

        encrypted_state.ensure_clients([client_id])
        credentials = encrypted_state.client_credentials(client_id)
        if credentials is None:
            return jsonify(
                {"error": "Client-API-Zugangsdaten sind nicht eingerichtet"}
            ), 409
        certificate_path = (
            app.extensions["certificate_directory"] / f"{client_id}.pem"
        )
        if not certificate_path.is_file():
            return jsonify(
                {"error": "Client-Zertifikat ist nicht hinterlegt"}
            ), 409
        stored_status = encrypted_state.statuses().get(client_id)
        status_data = (
            stored_status.get("data")
            if isinstance(stored_status, dict)
            else None
        )
        actuators = (
            status_data.get("actuators")
            if isinstance(status_data, dict)
            else None
        )
        has_schedule_setting = False
        if isinstance(actuators, list):
            for actuator in actuators:
                if (
                    not isinstance(actuator, dict)
                    or actuator.get("id") != actuator_id
                    or not isinstance(actuator.get("settings"), list)
                ):
                    continue
                if any(
                    isinstance(setting, dict)
                    and setting.get("id") == "scheduleRules"
                    and setting.get("type") == "schedule"
                    for setting in actuator["settings"]
                ):
                    has_schedule_setting = True
                    break
        if not has_schedule_setting:
            return jsonify(
                {"error": "Client bietet für diesen Aktor keine Zeitregeln an"}
            ), 409

        details = discovered[client_id]
        hostname = details.get("hostname")
        port = details.get("port")
        addresses = details.get("addresses")
        if (
            not isinstance(hostname, str)
            or isinstance(port, bool)
            or not isinstance(port, int)
            or not isinstance(addresses, list)
            or not all(isinstance(address, str) for address in addresses)
        ):
            return jsonify({"error": "Ungültige mDNS-Dienstinformationen"}), 502
        try:
            updated_status = app.extensions["schedule_writer"](
                client_id,
                hostname,
                port,
                addresses,
                str(certificate_path),
                credentials[0],
                credentials[1],
                schedule_rules,
            )
        except (DeviceApiError, OSError, RuntimeError, ValueError) as error:
            LOG.warning(
                "Could not update schedule rules on %s: %s",
                client_id,
                error,
            )
            return jsonify(
                {"error": f"Zeitregeln konnten nicht gespeichert werden: {error}"}
            ), 502
        updated_actuators = updated_status.get("actuators")
        confirmed_schedule = False
        if isinstance(updated_actuators, list):
            for actuator in updated_actuators:
                if (
                    not isinstance(actuator, dict)
                    or actuator.get("id") != actuator_id
                    or not isinstance(actuator.get("settings"), list)
                ):
                    continue
                if any(
                    isinstance(setting, dict)
                    and setting.get("id") == "scheduleRules"
                    and setting.get("type") == "schedule"
                    and setting.get("value") == schedule_rules
                    for setting in actuator["settings"]
                ):
                    confirmed_schedule = True
                    break
        if not confirmed_schedule:
            LOG.warning(
                "Client %s did not confirm the requested schedule rules",
                client_id,
            )
            return jsonify(
                {
                    "error": (
                        "Der Client hat die gespeicherten Zeitregeln nicht "
                        "bestätigt."
                    )
                }
            ), 502
        try:
            encrypted_state.update_status_data(
                client_id,
                updated_status,
                datetime.now(timezone.utc).isoformat(timespec="seconds"),
            )
        except (OSError, RuntimeError, TypeError, ValueError) as error:
            LOG.exception(
                "Device schedule changed on %s but controller state was not updated",
                client_id,
            )
            return jsonify(
                {
                    "error": (
                        "Zeitregeln wurden am Gerät gespeichert, aber der "
                        f"Controller-Status konnte nicht aktualisiert werden: {error}"
                    )
                }
            ), 500
        return jsonify({"message": "Zeitregeln am Client gespeichert."})

    @app.post(
        "/api/v1/clients/<client_id>/actuators/"
        "<actuator_id>/settings/<setting_id>"
    )
    def update_actuator_setting(
        client_id: str,
        actuator_id: str,
        setting_id: str,
    ):
        if not _same_origin_https_request():
            return jsonify({"error": "Same-origin HTTPS request required"}), 403
        if not _has_unlock_session(app):
            return jsonify({"error": "Unlock the controller first"}), 423
        discovery_instance = app.extensions["mdns_discovery"]
        discovered = (
            discovery_instance.snapshot()
            if discovery_instance is not None
            else {}
        )
        if (
            not CLIENT_ID_PATTERN.fullmatch(client_id)
            or client_id not in discovered
        ):
            return jsonify({"error": "Unknown or currently undiscovered client"}), 404
        payload = _json_object()
        if payload is None:
            return jsonify({"error": "Content-Type must be application/json"}), 415
        if set(payload) != {"value"}:
            return jsonify({"error": "Provide only value"}), 400

        stored_status = encrypted_state.statuses().get(client_id)
        status_data = (
            stored_status.get("data")
            if isinstance(stored_status, dict)
            else None
        )
        actuators = (
            status_data.get("actuators")
            if isinstance(status_data, dict)
            else None
        )
        setting = None
        if isinstance(actuators, list):
            for actuator in actuators:
                if (
                    not isinstance(actuator, dict)
                    or actuator.get("id") != actuator_id
                    or not isinstance(actuator.get("settings"), list)
                ):
                    continue
                setting = next(
                    (
                        item
                        for item in actuator["settings"]
                        if isinstance(item, dict)
                        and item.get("id") == setting_id
                    ),
                    None,
                )
                break
        if setting is None:
            return jsonify(
                {"error": "Einstellung dieses Aktors wurde nicht gefunden"}
            ), 409

        value = payload["value"]
        setting_type = setting.get("type")
        if setting_id == "mode" and setting_type == "enum":
            options = setting.get("options")
            if (
                not isinstance(options, list)
                or not all(isinstance(option, str) for option in options)
                or not isinstance(value, str)
                or value not in options
            ):
                return jsonify({"error": "Ungültiger Betriebsmodus"}), 400
        elif (
            setting_id == "defaultRunOnDurationMinutes"
            and setting_type in ("integer", "int")
        ):
            minimum = setting.get("min", 0)
            maximum = setting.get("max", 1440)
            if (
                isinstance(value, bool)
                or not isinstance(value, int)
                or isinstance(minimum, bool)
                or not isinstance(minimum, int)
                or isinstance(maximum, bool)
                or not isinstance(maximum, int)
                or not minimum <= value <= maximum
            ):
                return jsonify({"error": "Ungültige Standard-Nachlaufzeit"}), 400
        else:
            return jsonify(
                {"error": "Dieser Einstellungstyp kann nicht geändert werden"}
            ), 409

        encrypted_state.ensure_clients([client_id])
        credentials = encrypted_state.client_credentials(client_id)
        if credentials is None:
            return jsonify(
                {"error": "Client-API-Zugangsdaten sind nicht eingerichtet"}
            ), 409
        certificate_path = (
            app.extensions["certificate_directory"] / f"{client_id}.pem"
        )
        if not certificate_path.is_file():
            return jsonify(
                {"error": "Client-Zertifikat ist nicht hinterlegt"}
            ), 409
        details = discovered[client_id]
        hostname = details.get("hostname")
        port = details.get("port")
        addresses = details.get("addresses")
        if (
            not isinstance(hostname, str)
            or isinstance(port, bool)
            or not isinstance(port, int)
            or not isinstance(addresses, list)
            or not all(isinstance(address, str) for address in addresses)
        ):
            return jsonify({"error": "Ungültige mDNS-Dienstinformationen"}), 502
        try:
            updated_status = app.extensions["actuator_setting_writer"](
                client_id,
                hostname,
                port,
                addresses,
                str(certificate_path),
                credentials[0],
                credentials[1],
                setting_id,
                value,
            )
        except (DeviceApiError, OSError, RuntimeError, ValueError) as error:
            LOG.warning(
                "Could not update actuator setting %s on %s: %s",
                setting_id,
                client_id,
                error,
            )
            return jsonify(
                {"error": f"Aktoreinstellung konnte nicht gespeichert werden: {error}"}
            ), 502
        updated_actuators = updated_status.get("actuators")
        confirmed_value = False
        if isinstance(updated_actuators, list):
            for actuator in updated_actuators:
                if (
                    not isinstance(actuator, dict)
                    or actuator.get("id") != actuator_id
                    or not isinstance(actuator.get("settings"), list)
                ):
                    continue
                if any(
                    isinstance(item, dict)
                    and item.get("id") == setting_id
                    and item.get("value") == value
                    for item in actuator["settings"]
                ):
                    confirmed_value = True
                    break
        if not confirmed_value:
            LOG.warning(
                "Client %s did not confirm actuator setting %s",
                client_id,
                setting_id,
            )
            return jsonify(
                {"error": "Der Client hat die Aktoreinstellung nicht bestätigt."}
            ), 502
        try:
            encrypted_state.update_status_data(
                client_id,
                updated_status,
                datetime.now(timezone.utc).isoformat(timespec="seconds"),
            )
        except (OSError, RuntimeError, TypeError, ValueError) as error:
            LOG.exception(
                "Actuator setting changed on %s but controller state was not updated",
                client_id,
            )
            return jsonify(
                {
                    "error": (
                        "Einstellung wurde am Gerät gespeichert, aber der "
                        f"Controller-Status konnte nicht aktualisiert werden: {error}"
                    )
                }
            ), 500
        return jsonify({"message": "Aktoreinstellung am Client gespeichert."})

    @app.post("/api/v1/clients/<client_id>/certificate")
    def upload_certificate(client_id: str):
        if not _same_origin_https_request():
            return jsonify({"error": "Same-origin HTTPS request required"}), 403
        if not _has_unlock_session(app):
            return jsonify({"error": "Unlock the controller first"}), 423
        discovery_instance = app.extensions["mdns_discovery"]
        discovered = (
            discovery_instance.snapshot()
            if discovery_instance is not None
            else {}
        )
        if (
            not CLIENT_ID_PATTERN.fullmatch(client_id)
            or client_id not in discovered
        ):
            return jsonify({"error": "Unknown or currently undiscovered client"}), 404

        if not request.mimetype == "multipart/form-data":
            return jsonify({"error": "Upload a PEM certificate file"}), 415
        uploaded_file = request.files.get("certificate")
        if uploaded_file is None:
            return jsonify({"error": "Select a PEM certificate file"}), 400
        certificate = uploaded_file.read(MAX_CERTIFICATE_BYTES + 1)
        if not certificate or len(certificate) > MAX_CERTIFICATE_BYTES:
            return jsonify(
                {"error": "Certificate must be between 1 byte and 64 KiB"}
            ), 400
        try:
            certificate_text = certificate.decode("ascii")
            if (
                "-----BEGIN CERTIFICATE-----" not in certificate_text
                or PRIVATE_KEY_MARKER.search(certificate_text)
            ):
                raise ValueError(
                    "Upload a public PEM certificate, not a private key"
                )
            ssl.create_default_context().load_verify_locations(
                cadata=certificate_text
            )
        except (UnicodeDecodeError, ssl.SSLError, ValueError) as error:
            return jsonify(
                {"error": f"Invalid public PEM certificate: {error}"}
            ), 400

        certificate_directory: Path = app.extensions["certificate_directory"]
        temporary_path: str | None = None
        try:
            certificate_directory.mkdir(parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(
                mode="wb",
                prefix=".certificate-",
                dir=certificate_directory,
                delete=False,
            ) as temporary_file:
                temporary_path = temporary_file.name
                temporary_file.write(certificate)
                temporary_file.flush()
                os.fsync(temporary_file.fileno())
            os.replace(
                temporary_path,
                certificate_directory / f"{client_id}.pem",
            )
        except OSError as error:
            LOG.error("Could not store client certificate for %s: %s", client_id, error)
            return jsonify({"error": "Could not store client certificate"}), 500
        finally:
            if temporary_path is not None and os.path.exists(temporary_path):
                os.unlink(temporary_path)

        LOG.info("Stored public server certificate for %s", client_id)
        return jsonify(
            {
                "clientId": client_id,
                "certificateUploaded": True,
                "message": "Öffentliches Zertifikat gespeichert.",
            }
        )

    @app.errorhandler(413)
    def request_too_large(_error):
        return jsonify({"error": "Certificate upload exceeds 64 KiB"}), 413

    return app


def _json_object() -> dict[str, object] | None:
    if not request.is_json:
        return None
    payload = request.get_json(silent=True)
    return payload if isinstance(payload, dict) else None


def _same_origin_https_request() -> bool:
    origin = request.headers.get("Origin")
    if not origin:
        return False
    try:
        origin_url = urlsplit(origin)
    except ValueError:
        return False
    return (
        origin_url.scheme == "https"
        and origin_url.netloc == request.host
        and not origin_url.path
        and not origin_url.query
        and not origin_url.fragment
    )


def _has_unlock_session(app: Flask) -> bool:
    active_token = app.extensions["unlock_token"]
    session_token = session.get("unlockToken")
    return (
        active_token is not None
        and isinstance(session_token, str)
        and hmac.compare_digest(session_token, active_token)
        and app.extensions["credential_store"].is_unlocked
    )


def _unlock_retry_after(app: Flask) -> int:
    with app.extensions["unlock_attempt_lock"]:
        remaining = app.extensions["unlock_blocked_until"] - time.monotonic()
        return max(0, int(remaining + 0.999))


def _record_failed_unlock(app: Flask) -> None:
    with app.extensions["unlock_attempt_lock"]:
        app.extensions["unlock_failures"] += 1
        if app.extensions["unlock_failures"] >= MAX_FAILED_UNLOCKS:
            app.extensions["unlock_blocked_until"] = (
                time.monotonic() + UNLOCK_LOCKOUT_SECONDS
            )
            app.extensions["unlock_failures"] = 0


def _reset_unlock_failures(app: Flask) -> None:
    with app.extensions["unlock_attempt_lock"]:
        app.extensions["unlock_failures"] = 0
        app.extensions["unlock_blocked_until"] = 0.0


def main() -> None:
    logging.basicConfig(
        level=os.environ.get("LOG_LEVEL", "INFO").upper(),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    discovery = MdnsClientDiscovery()
    try:
        discovery.start()
    except OSError as error:
        LOG.exception("Could not start mDNS discovery")
        discovery_error = str(error)
    else:
        discovery_error = None

    app = create_app(
        discovery=discovery,
    )
    app.extensions["discovery_error"] = discovery_error
    setup_token = app.extensions["setup_token"]
    if setup_token is not None:
        LOG.warning("One-time first-run setup token: %s", setup_token)
    bind_host = os.environ.get("APP_BIND_HOST", "127.0.0.1")
    LOG.info("Starting HomeNodes client list on %s:8000", bind_host)
    try:
        serve(app, host=bind_host, port=8000, threads=4)
    finally:
        try:
            app.extensions["status_service"].stop()
        finally:
            app.extensions["credential_store"].lock()
            discovery.close()


if __name__ == "__main__":
    main()
