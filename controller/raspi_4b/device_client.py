from __future__ import annotations

import base64
import http.client
import ipaddress
import json
import re
import socket
import ssl
from typing import Callable, Sequence

from client_discovery import CLIENT_ID_PATTERN


MAX_RESPONSE_BYTES = 64 * 1024
MAX_SCHEDULE_RULES = 8
MAX_RUN_ON_MINUTES = 1440
TIME_OF_DAY_PATTERN = re.compile(r"(?:[01]\d|2[0-3]):[0-5]\d")

ScheduleWriter = Callable[
    [str, str, int, list[str], str, str, str, object],
    dict[str, object],
]
ActuatorSettingWriter = Callable[
    [str, str, int, list[str], str, str, str, str, object],
    dict[str, object],
]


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
    return _request_client_json(
        client_id,
        hostname,
        port,
        addresses,
        certificate_path,
        api_user,
        api_password,
        "GET",
        "/api/v1/status",
        timeout_seconds=timeout_seconds,
    )


def write_client_schedule(
    client_id: str,
    hostname: str,
    port: int,
    addresses: Sequence[str],
    certificate_path: str,
    api_user: str,
    api_password: str,
    schedule_rules: object,
    timeout_seconds: float = 6.0,
) -> dict[str, object]:
    rules = validate_schedule_rules(schedule_rules)
    body = json.dumps(
        {"scheduleRules": rules},
        ensure_ascii=False,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")
    return _request_client_json(
        client_id,
        hostname,
        port,
        addresses,
        certificate_path,
        api_user,
        api_password,
        "POST",
        "/api/v1/settings",
        body=body,
        timeout_seconds=timeout_seconds,
    )


def write_client_actuator_setting(
    client_id: str,
    hostname: str,
    port: int,
    addresses: Sequence[str],
    certificate_path: str,
    api_user: str,
    api_password: str,
    setting_id: str,
    value: object,
    timeout_seconds: float = 6.0,
) -> dict[str, object]:
    if setting_id == "mode":
        if value not in ("on", "off", "auto"):
            raise ValueError("Unsupported actuator mode")
        path = "/api/v1/light"
        body_data = {"mode": value}
    elif setting_id == "defaultRunOnDurationMinutes":
        if (
            isinstance(value, bool)
            or not isinstance(value, int)
            or not 0 <= value <= MAX_RUN_ON_MINUTES
        ):
            raise ValueError("Standard-Nachlaufzeit muss zwischen 0 und 1440 liegen")
        path = "/api/v1/settings"
        body_data = {setting_id: value}
    else:
        raise ValueError("Unsupported actuator setting")
    body = json.dumps(
        body_data,
        ensure_ascii=False,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")
    return _request_client_json(
        client_id,
        hostname,
        port,
        addresses,
        certificate_path,
        api_user,
        api_password,
        "POST",
        path,
        body=body,
        timeout_seconds=timeout_seconds,
    )


def validate_schedule_rules(value: object) -> list[dict[str, object]]:
    if not isinstance(value, list) or len(value) > MAX_SCHEDULE_RULES:
        raise ValueError("Zeitregeln müssen eine Liste mit höchstens 8 Einträgen sein")
    rules: list[dict[str, object]] = []
    for rule in value:
        if not isinstance(rule, dict):
            raise ValueError("Jede Zeitregel muss ein Objekt sein")
        allowed_fields = {
            "startTime",
            "endTime",
            "operatingMode",
            "runOnDurationMinutes",
        }
        required_fields = {"startTime", "endTime", "operatingMode"}
        if (
            not required_fields.issubset(rule)
            or not set(rule).issubset(allowed_fields)
        ):
            raise ValueError("Zeitregel enthält ungültige Felder")
        start_time = rule["startTime"]
        end_time = rule["endTime"]
        operating_mode = rule["operatingMode"]
        if (
            not isinstance(start_time, str)
            or not TIME_OF_DAY_PATTERN.fullmatch(start_time)
            or not isinstance(end_time, str)
            or not TIME_OF_DAY_PATTERN.fullmatch(end_time)
            or start_time == end_time
            or operating_mode not in ("on", "off", "auto")
        ):
            raise ValueError("Zeitregel enthält ungültige Uhrzeiten oder Betriebsart")
        normalized: dict[str, object] = {
            "startTime": start_time,
            "endTime": end_time,
            "operatingMode": operating_mode,
        }
        if "runOnDurationMinutes" in rule:
            duration = rule["runOnDurationMinutes"]
            if (
                operating_mode != "auto"
                or isinstance(duration, bool)
                or not isinstance(duration, int)
                or not 0 <= duration <= MAX_RUN_ON_MINUTES
            ):
                raise ValueError("Zeitregel-Nachlaufzeit ist ungültig")
            normalized["runOnDurationMinutes"] = duration
        rules.append(normalized)
    return rules


def _request_client_json(
    client_id: str,
    hostname: str,
    port: int,
    addresses: Sequence[str],
    certificate_path: str,
    api_user: str,
    api_password: str,
    method: str,
    path: str,
    body: bytes | None = None,
    timeout_seconds: float = 6.0,
) -> dict[str, object]:
    if (method, path) not in {
        ("GET", "/api/v1/status"),
        ("POST", "/api/v1/settings"),
        ("POST", "/api/v1/light"),
    }:
        raise ValueError("Unsupported client API operation")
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
            request_headers = dict(headers)
            if body is not None:
                request_headers["Content-Type"] = "application/json"
                connection.request(
                    method,
                    path,
                    body=body,
                    headers=request_headers,
                )
            else:
                connection.request(method, path, headers=request_headers)
            response = connection.getresponse()
            status_code = response.status
            response_body = response.read(MAX_RESPONSE_BYTES + 1)
        except (OSError, ssl.SSLError, http.client.HTTPException) as error:
            last_connection_error = error
            continue
        finally:
            connection.close()

        if len(response_body) > MAX_RESPONSE_BYTES:
            raise DeviceApiError("Client API response exceeds 64 KiB")
        if not 200 <= status_code < 300:
            raise DeviceApiError(f"Client API returned HTTP {status_code}")
        try:
            payload = json.loads(
                response_body,
                parse_constant=_reject_json_constant,
            )
        except (UnicodeDecodeError, json.JSONDecodeError, ValueError) as error:
            raise DeviceApiError("Client returned invalid JSON") from error
        if not isinstance(payload, dict):
            raise DeviceApiError("Client API response must be a JSON object")
        return payload

    raise DeviceApiError(
        f"Could not reach {hostname} at any discovered IPv4 address: "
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
