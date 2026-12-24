from __future__ import annotations

import hmac
import logging
import os
import re
import ssl
import tempfile
from pathlib import Path
from typing import Protocol
from urllib.parse import urlsplit

from flask import Flask, jsonify, render_template, request
from waitress import serve

from client_discovery import CLIENT_ID_PATTERN, MdnsClientDiscovery


LOG = logging.getLogger("homenodes.raspi_4b")
MAX_CERTIFICATE_BYTES = 64 * 1024
UPLOAD_USERNAME = "controller"
PRIVATE_KEY_MARKER = re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----")


class Discovery(Protocol):
    def snapshot(self) -> dict[str, dict[str, object]]: ...


def create_app(
    discovery: Discovery | None = None,
    certificate_directory: str | Path | None = None,
    upload_password: str | None = None,
) -> Flask:
    app = Flask(__name__)
    app.config["MAX_CONTENT_LENGTH"] = 2 * MAX_CERTIFICATE_BYTES
    app.extensions["mdns_discovery"] = discovery
    app.extensions["certificate_directory"] = Path(
        certificate_directory
        or os.environ.get("CERTIFICATE_DIR", "/certs/clients")
    )
    app.extensions["certificate_upload_password"] = (
        upload_password
        if upload_password is not None
        else os.environ.get("CERTIFICATE_UPLOAD_PASSWORD", "")
    )
    app.extensions["discovery_error"] = None

    @app.get("/")
    def dashboard():
        return render_template("index.html")

    @app.get("/api/v1/clients")
    def clients():
        discovery_instance = app.extensions["mdns_discovery"]
        discovered = (
            discovery_instance.snapshot()
            if discovery_instance is not None
            else {}
        )
        certificate_directory = app.extensions["certificate_directory"]
        result = []
        for client_id, details in sorted(discovered.items()):
            result.append(
                {
                    **details,
                    "certificateUploaded": (
                        certificate_directory / f"{client_id}.pem"
                    ).is_file(),
                }
            )
        return jsonify(
            {
                "clients": result,
                "discoveryError": app.extensions["discovery_error"],
            }
        )

    @app.post("/api/v1/clients/<client_id>/certificate")
    def upload_certificate(client_id: str):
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

        password = app.extensions["certificate_upload_password"]
        if not password:
            return jsonify(
                {"error": "Certificate upload password is not configured"}
            ), 503
        authorization = request.authorization
        if (
            authorization is None
            or authorization.type.lower() != "basic"
            or not hmac.compare_digest(
                authorization.username.encode("utf-8"),
                UPLOAD_USERNAME.encode("utf-8"),
            )
            or not hmac.compare_digest(
                authorization.password.encode("utf-8"),
                password.encode("utf-8"),
            )
        ):
            response = jsonify({"error": "Authentication required"})
            response.headers["WWW-Authenticate"] = (
                'Basic realm="HomeNodes certificate upload"'
            )
            return response, 401

        origin = request.headers.get("Origin")
        if not origin:
            return jsonify({"error": "Same-origin upload required"}), 403
        origin_url = urlsplit(origin)
        if (
            origin_url.scheme != "https"
            or origin_url.netloc != request.host
            or origin_url.path
            or origin_url.query
            or origin_url.fragment
        ):
            return jsonify({"error": "Same-origin upload required"}), 403

        uploaded_file = request.files.get("certificate")
        if uploaded_file is None:
            return jsonify({"error": "Select a PEM certificate file"}), 400
        certificate = uploaded_file.read(MAX_CERTIFICATE_BYTES + 1)
        if not certificate or len(certificate) > MAX_CERTIFICATE_BYTES:
            return jsonify({"error": "Certificate must be between 1 byte and 64 KiB"}), 400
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
        certificate_directory.mkdir(parents=True, exist_ok=True)
        temporary_path: str | None = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="wb",
                prefix=".certificate-",
                dir=certificate_directory,
                delete=False,
            ) as temporary_file:
                temporary_path = temporary_file.name
                temporary_file.write(certificate)
            os.replace(
                temporary_path,
                certificate_directory / f"{client_id}.pem",
            )
        finally:
            if temporary_path is not None and os.path.exists(temporary_path):
                os.unlink(temporary_path)

        LOG.info("Stored public server certificate for %s", client_id)
        return jsonify(
            {
                "clientId": client_id,
                "certificateUploaded": True,
                "message": "Zertifikat hinterlegt; TLS-Hostname wird beim API-Aufruf geprüft.",
            }
        )

    @app.errorhandler(413)
    def request_too_large(_error):
        return jsonify({"error": "Certificate upload exceeds 64 KiB"}), 413

    return app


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

    app = create_app(discovery=discovery)
    app.extensions["discovery_error"] = discovery_error
    bind_host = os.environ.get("APP_BIND_HOST", "127.0.0.1")
    LOG.info("Starting HomeNodes client list on %s:8000", bind_host)
    try:
        serve(app, host=bind_host, port=8000, threads=4)
    finally:
        discovery.close()


if __name__ == "__main__":
    main()
