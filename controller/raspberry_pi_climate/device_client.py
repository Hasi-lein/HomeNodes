from __future__ import annotations

import base64
import json
import ssl
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from camera_client import DeviceApiError
from client_discovery import CLIENT_ID_PATTERN


MAX_RESPONSE_BYTES = 64 * 1024
DISCOVERED_POST_PATHS = {
    "/api/v1/relay",
    "/api/v1/settings",
    "/api/v1/light",
    "/api/v1/camera",
    "/api/v1/camera/capture",
}


class Esp32DiscoveredApi:
    def __init__(
        self,
        client_id: str,
        username: str,
        password: str,
        ca_certificate_path: str,
        port: int = 443,
        timeout_seconds: float = 6.0,
    ) -> None:
        if not CLIENT_ID_PATTERN.fullmatch(client_id):
            raise ValueError("Invalid discovered ESP32 client ID")
        if not username or not password:
            raise ValueError("ESP32 API username and password must be configured")
        if port < 1 or port > 65535:
            raise ValueError("Discovered ESP32 HTTPS port is invalid")

        self.client_id = client_id
        self.base_url = f"https://{client_id}.local:{port}"
        self.authorization = "Basic " + base64.b64encode(
            f"{username}:{password}".encode("utf-8")
        ).decode("ascii")
        self.tls_context = ssl.create_default_context(cafile=ca_certificate_path)
        self.timeout_seconds = timeout_seconds

    def read_status(self) -> dict[str, object]:
        return self._request("/api/v1/status", "GET")

    def request(
        self, path: str, method: str, body: dict[str, object] | None
    ) -> dict[str, object]:
        if method != "POST" or path not in DISCOVERED_POST_PATHS:
            raise ValueError("Unsupported discovered ESP32 API method")
        return self._request(path, method, body)

    def _request(
        self,
        path: str,
        method: str,
        body: dict[str, object] | None = None,
    ) -> dict[str, object]:
        encoded_body = (
            json.dumps(body, separators=(",", ":"), allow_nan=False).encode("utf-8")
            if body is not None
            else None
        )
        request = Request(
            self.base_url + path,
            data=encoded_body,
            method=method,
            headers={
                "Accept": "application/json",
                "Authorization": self.authorization,
                **(
                    {"Content-Type": "application/json"}
                    if encoded_body is not None
                    else {}
                ),
            },
        )
        try:
            with urlopen(
                request,
                timeout=self.timeout_seconds,
                context=self.tls_context,
            ) as response:
                status_code = response.status
                response_body = response.read(MAX_RESPONSE_BYTES + 1)
        except HTTPError as error:
            status_code = error.code
            response_body = error.read(MAX_RESPONSE_BYTES + 1)
        except URLError as error:
            raise DeviceApiError(
                f"ESP32 API request failed: {error.reason}"
            ) from error

        if len(response_body) > MAX_RESPONSE_BYTES:
            raise DeviceApiError("ESP32 API response exceeds 64 KiB")
        try:
            payload = json.loads(response_body)
        except (UnicodeDecodeError, json.JSONDecodeError) as error:
            raise DeviceApiError(
                "ESP32 API returned invalid JSON", status_code
            ) from error
        if not isinstance(payload, dict):
            raise DeviceApiError(
                "ESP32 API response must be a JSON object", status_code
            )
        if not 200 <= status_code < 300:
            message = payload.get("error", f"HTTP {status_code}")
            raise DeviceApiError(
                f"ESP32 API rejected the request: {message}", status_code
            )
        return payload
