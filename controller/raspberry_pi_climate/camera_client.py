from __future__ import annotations

import base64
import json
import ssl
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit, urlunsplit
from urllib.request import Request, urlopen


MAX_RESPONSE_BYTES = 64 * 1024
CAMERA_METHOD_PATHS = {
    "/api/v1/status",
    "/api/v1/light",
    "/api/v1/camera",
    "/api/v1/camera/capture",
}


class DeviceApiError(RuntimeError):
    def __init__(self, message: str, status_code: int = 502) -> None:
        super().__init__(message)
        self.status_code = status_code


class Esp32CameraApi:
    def __init__(
        self,
        status_url: str,
        username: str,
        password: str,
        ca_certificate_path: str,
        timeout_seconds: float = 6.0,
    ) -> None:
        parsed_url = urlsplit(status_url)
        if (
            parsed_url.scheme != "https"
            or not parsed_url.hostname
            or parsed_url.path.rstrip("/") != "/api/v1/status"
            or parsed_url.query
            or parsed_url.fragment
        ):
            raise ValueError(
                "CAMERA_STATUS_URL must be an HTTPS URL ending in /api/v1/status"
            )
        if not username or not password:
            raise ValueError("Camera ESP32 API credentials must be configured")

        self.status_url = status_url
        self.base_url = urlunsplit(
            (parsed_url.scheme, parsed_url.netloc, "", "", "")
        )
        self.authorization = "Basic " + base64.b64encode(
            f"{username}:{password}".encode("utf-8")
        ).decode("ascii")
        self.tls_context = ssl.create_default_context(cafile=ca_certificate_path)
        self.timeout_seconds = timeout_seconds

    def read_status(self) -> dict[str, object]:
        return self.request("/api/v1/status")

    def request(
        self,
        path: str,
        method: str = "GET",
        body: dict[str, object] | None = None,
    ) -> dict[str, object]:
        if path not in CAMERA_METHOD_PATHS:
            raise ValueError("Unsupported terrace-camera API path")
        if method != ("GET" if path == "/api/v1/status" else "POST"):
            raise ValueError("Unsupported terrace-camera API method")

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
                f"Terrace-camera API request failed: {error.reason}"
            ) from error

        if len(response_body) > MAX_RESPONSE_BYTES:
            raise DeviceApiError("Terrace-camera API response exceeds 64 KiB")
        try:
            payload = json.loads(response_body)
        except (UnicodeDecodeError, json.JSONDecodeError) as error:
            raise DeviceApiError(
                "Terrace-camera API returned invalid JSON", status_code
            ) from error
        if not isinstance(payload, dict):
            raise DeviceApiError(
                "Terrace-camera API response must be a JSON object", status_code
            )
        if not 200 <= status_code < 300:
            message = payload.get("error", f"HTTP {status_code}")
            raise DeviceApiError(
                f"Terrace-camera API rejected the request: {message}",
                status_code,
            )
        return payload
