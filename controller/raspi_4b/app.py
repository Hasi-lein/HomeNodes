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
from pathlib import Path
from typing import Protocol
from urllib.parse import urlsplit

from flask import Flask, jsonify, render_template, request, session
from waitress import serve

from client_discovery import CLIENT_ID_PATTERN, MdnsClientDiscovery
from credential_store import (
    DEFAULT_REFRESH_INTERVAL_SECONDS,
    EncryptedStateError,
    EncryptedStateStore,
    InvalidPassphrase,
    MIN_PASSPHRASE_LENGTH,
)
from device_client import read_client_status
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
        return jsonify(
            {
                "client": client_payload(
                    client_id,
                    discovered[client_id],
                    has_session,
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
        if set(payload) != {
            "apiUser",
            "apiPassword",
            "refreshIntervalSeconds",
        }:
            return jsonify(
                {
                    "error": (
                        "Provide apiUser, apiPassword, and "
                        "refreshIntervalSeconds"
                    )
                }
            ), 400
        try:
            encrypted_state.update_client_settings(
                client_id,
                payload["apiUser"],
                payload["apiPassword"],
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
                    "Client-Zugangsdaten und Aktualisierungsintervall "
                    "verschlüsselt gespeichert."
                )
            }
        )

    def client_payload(client_id: str, details: dict[str, object], unlocked: bool):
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
            encrypted_state.statuses().get(client_id)
            if unlocked
            else None
        )
        return {
            **details,
            "certificateUploaded": (
                certificate_directory / f"{client_id}.pem"
            ).is_file(),
            **settings,
            "status": status_data,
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
            client_payload(client_id, details, has_session)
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
