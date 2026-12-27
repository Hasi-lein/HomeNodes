from __future__ import annotations

import base64
import json
import ssl
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from client_discovery import CLIENT_ID_PATTERN


MAX_RESPONSE_BYTES = 64 * 1024


class DeviceApiError(RuntimeError):
    pass


def read_client_status(
    client_id: str,
    hostname: str,
    port: int,
    certificate_path: str,
    api_user: str,
    api_password: str,
    timeout_seconds: float = 6.0,
) -> dict[str, object]:
    if (
        not CLIENT_ID_PATTERN.fullmatch(client_id)
        or hostname != f"{client_id}.local"
        or isinstance(port, bool)
        or not isinstance(port, int)
        or not 1 <= port <= 65535
    ):
        raise ValueError("Invalid discovered client endpoint")
    if not api_user or not api_password:
        raise ValueError("API credentials are not configured")

    context = ssl.create_default_context(cafile=certificate_path)
    token = base64.b64encode(
        f"{api_user}:{api_password}".encode("utf-8")
    ).decode("ascii")
    request = Request(
        f"https://{hostname}:{port}/api/v1/status",
        method="GET",
        headers={
            "Accept": "application/json",
            "Authorization": f"Basic {token}",
        },
    )
    try:
        with urlopen(
            request,
            timeout=timeout_seconds,
            context=context,
        ) as response:
            status_code = response.status
            response_body = response.read(MAX_RESPONSE_BYTES + 1)
    except HTTPError as error:
        raise DeviceApiError(f"Client returned HTTP {error.code}") from error
    except (URLError, TimeoutError, OSError) as error:
        raise DeviceApiError(f"Client status request failed: {error}") from error

    if len(response_body) > MAX_RESPONSE_BYTES:
        raise DeviceApiError("Client status response exceeds 64 KiB")
    if not 200 <= status_code < 300:
        raise DeviceApiError(f"Client returned HTTP {status_code}")
    try:
        payload = json.loads(response_body, parse_constant=_reject_json_constant)
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise DeviceApiError("Client returned invalid JSON") from error
    if not isinstance(payload, dict):
        raise DeviceApiError("Client status response must be a JSON object")
    return payload


def _reject_json_constant(value: str) -> None:
    raise ValueError(f"Invalid JSON constant: {value}")
