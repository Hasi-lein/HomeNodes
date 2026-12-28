from __future__ import annotations

import base64
import http.client
import ipaddress
import json
import socket
import ssl
from typing import Sequence

from client_discovery import CLIENT_ID_PATTERN


MAX_RESPONSE_BYTES = 64 * 1024


class DeviceApiError(RuntimeError):
    pass


class MdnsHTTPSConnection(http.client.HTTPSConnection):
    def __init__(
        self,
        hostname: str,
        port: int,
        address: str,
        **kwargs: object,
    ) -> None:
        super().__init__(hostname, port, **kwargs)
        self.address = address

    def connect(self) -> None:
        self.sock = socket.create_connection(
            (self.address, self.port),
            self.timeout,
            self.source_address,
        )
        if self._tunnel_host:
            self._tunnel()
        server_hostname = self._tunnel_host or self.host
        self.sock = self._context.wrap_socket(
            self.sock,
            server_hostname=server_hostname,
        )


def read_client_status(
    client_id: str,
    hostname: str,
    port: int,
    addresses: Sequence[str],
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
    validated_addresses = _validated_ipv4_addresses(addresses)

    context = ssl.create_default_context(cafile=certificate_path)
    token = base64.b64encode(
        f"{api_user}:{api_password}".encode("utf-8")
    ).decode("ascii")
    headers = {
        "Accept": "application/json",
        "Authorization": f"Basic {token}",
    }

    last_connection_error: OSError | ssl.SSLError | None = None
    for address in validated_addresses:
        connection = MdnsHTTPSConnection(
            hostname,
            port,
            address,
            timeout=timeout_seconds,
            context=context,
        )
        try:
            connection.request("GET", "/api/v1/status", headers=headers)
            response = connection.getresponse()
            status_code = response.status
            response_body = response.read(MAX_RESPONSE_BYTES + 1)
        except (OSError, ssl.SSLError, http.client.HTTPException) as error:
            last_connection_error = error
            continue
        finally:
            connection.close()

        if len(response_body) > MAX_RESPONSE_BYTES:
            raise DeviceApiError("Client status response exceeds 64 KiB")
        if not 200 <= status_code < 300:
            raise DeviceApiError(f"Client returned HTTP {status_code}")
        try:
            payload = json.loads(
                response_body,
                parse_constant=_reject_json_constant,
            )
        except (UnicodeDecodeError, json.JSONDecodeError, ValueError) as error:
            raise DeviceApiError("Client returned invalid JSON") from error
        if not isinstance(payload, dict):
            raise DeviceApiError("Client status response must be a JSON object")
        return payload

    raise DeviceApiError(
        f"Could not connect to {hostname} at any discovered IPv4 address: "
        f"{last_connection_error}"
    ) from last_connection_error


def _validated_ipv4_addresses(addresses: Sequence[str]) -> list[str]:
    if not isinstance(addresses, (list, tuple)) or not addresses:
        raise ValueError("No IPv4 address was discovered for the client")
    validated = []
    for address in addresses:
        if not isinstance(address, str):
            raise ValueError("Invalid discovered client address")
        try:
            parsed = ipaddress.ip_address(address)
        except ValueError as error:
            raise ValueError("Invalid discovered client address") from error
        if parsed.version != 4:
            raise ValueError("Only discovered IPv4 addresses are supported")
        normalized = str(parsed)
        if normalized not in validated:
            validated.append(normalized)
    return validated


def _reject_json_constant(value: str) -> None:
    raise ValueError(f"Invalid JSON constant: {value}")
