from __future__ import annotations

import json
import logging
import math
import os
import tempfile
import threading
import time
from collections import deque
from datetime import datetime, timezone
from pathlib import Path
from typing import Protocol
from urllib.parse import urlsplit

from flask import Flask, jsonify, render_template, request
from waitress import serve

from client_discovery import (
    CLIENT_ID_PATTERN,
    MdnsClientDiscovery,
    client_id_from_hostname,
)
from sensor import (
    MAX_TARGET_TEMPERATURE_C,
    MIN_TARGET_TEMPERATURE_C,
    Esp32ClimateApi,
    decode_environment_status,
)
from app_cam import (
    MAX_IMAGE_BYTES,
    MAX_MULTIPART_OVERHEAD_BYTES,
    camera_api,
)
from camera_client import DeviceApiError, Esp32CameraApi
from device_client import Esp32DiscoveredApi


LOG = logging.getLogger("homenodes.climate")
MAX_RECORDS = 10_000
COMPACTION_BATCH = 1_000
GRAPH_RANGES_HOURS = {1, 6, 24, 168, 720}
CLIENT_DEFINITIONS = (
    {
        "id": "esp32-relay-01",
        "name": "Raumklima und Heizung",
        "description": "Temperatur, Luftfeuchtigkeit, Akku und Heizungsrelais",
        "fallbackMethods": [
            {"method": "GET", "path": "/api/v1/status"},
            {"method": "POST", "path": "/api/v1/relay"},
            {"method": "POST", "path": "/api/v1/settings"},
        ],
    },
    {
        "id": "homenodes-terrace-cam-01",
        "name": "Terrassenkamera",
        "description": "Kamera, Bewegung, Licht und Außensensor",
        "fallbackMethods": [
            {"method": "GET", "path": "/api/v1/status"},
            {"method": "POST", "path": "/api/v1/light"},
            {"method": "POST", "path": "/api/v1/camera"},
            {"method": "POST", "path": "/api/v1/camera/capture"},
        ],
    },
)


class Sensor(Protocol):
    def read(self) -> dict[str, object]: ...

    def set_target_temperature(
        self, target_temperature_c: float
    ) -> dict[str, object]: ...


class ClimateState:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.last_error: str | None = None
        self.last_success_at: str | None = None
        self.heater: dict[str, object] | None = None

    def record_success(self, sampled_at: str, heater: dict[str, object]) -> None:
        with self._lock:
            self.last_success_at = sampled_at
            self.last_error = None
            self.heater = heater

    def record_error(self, error: str) -> None:
        with self._lock:
            self.last_error = error

    def update_heater(self, heater: dict[str, object]) -> None:
        with self._lock:
            self.heater = heater

    def snapshot(self) -> dict[str, object]:
        with self._lock:
            return {
                "lastSuccessAt": self.last_success_at,
                "lastError": self.last_error,
                "heater": self.heater,
            }


class JsonLinesStore:
    def __init__(
        self,
        file_path: str,
        max_records: int = MAX_RECORDS,
        compaction_batch: int = COMPACTION_BATCH,
    ) -> None:
        self.path = Path(file_path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.max_records = max_records
        self.compaction_batch = compaction_batch
        self._lock = threading.Lock()
        self._records: deque[dict[str, object]] = deque(maxlen=max_records)
        self._record_count = self._load()

        if self._record_count >= self.max_records + self.compaction_batch:
            self._compact()

    def _load(self) -> int:
        if not self.path.exists():
            return 0

        record_count = 0
        with self.path.open(encoding="utf-8") as data_file:
            for line_number, line in enumerate(data_file, start=1):
                try:
                    record = json.loads(line)
                except json.JSONDecodeError as error:
                    LOG.error(
                        "Ignoring invalid JSON record at %s:%d: %s",
                        self.path,
                        line_number,
                        error,
                    )
                    continue
                if not self._is_valid_record(record):
                    LOG.error(
                        "Ignoring invalid climate record at %s:%d",
                        self.path,
                        line_number,
                    )
                    continue
                self._records.append(record)
                record_count += 1
        return record_count

    @staticmethod
    def _is_valid_record(record: object) -> bool:
        if not isinstance(record, dict):
            return False
        sampled_at = record.get("sampledAt")
        temperature = record.get("temperatureC")
        humidity = record.get("humidityPercent")
        battery_voltage = record.get("batteryVoltageV")
        if not isinstance(sampled_at, str):
            return False
        if isinstance(temperature, bool) or not isinstance(temperature, (int, float)):
            return False
        if isinstance(humidity, bool) or not isinstance(humidity, (int, float)):
            return False
        if not math.isfinite(temperature) or not math.isfinite(humidity):
            return False
        if battery_voltage is not None and (
            isinstance(battery_voltage, bool)
            or not isinstance(battery_voltage, (int, float))
            or not math.isfinite(battery_voltage)
        ):
            return False
        try:
            timestamp = datetime.fromisoformat(sampled_at)
        except ValueError:
            return False
        return timestamp.tzinfo is not None

    def append(self, record: dict[str, object]) -> None:
        if not self._is_valid_record(record):
            raise ValueError("Climate record has an invalid shape")

        serialized = json.dumps(record, separators=(",", ":"), allow_nan=False)
        with self._lock:
            with self.path.open("a", encoding="utf-8") as data_file:
                data_file.write(serialized + "\n")
            self._records.append(record)
            self._record_count += 1

            if self._record_count >= self.max_records + self.compaction_batch:
                self._compact()

    def _compact(self) -> None:
        temporary_path: str | None = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="w",
                encoding="utf-8",
                dir=self.path.parent,
                prefix=f"{self.path.name}.",
                suffix=".tmp",
                delete=False,
            ) as data_file:
                temporary_path = data_file.name
                for record in self._records:
                    data_file.write(
                        json.dumps(record, separators=(",", ":"), allow_nan=False)
                        + "\n"
                    )
                data_file.flush()
                os.fsync(data_file.fileno())
            os.replace(temporary_path, self.path)
        except OSError:
            if temporary_path is not None:
                try:
                    os.unlink(temporary_path)
                except FileNotFoundError:
                    pass
            raise
        self._record_count = len(self._records)
        LOG.info("Compacted climate log to %d records", self._record_count)

    def latest(self) -> dict[str, object] | None:
        with self._lock:
            return self._records[-1] if self._records else None

    def since(self, start_time: float) -> list[dict[str, object]]:
        with self._lock:
            records = list(self._records)

        matching = []
        for record in records:
            sampled_at = datetime.fromisoformat(record["sampledAt"]).timestamp()
            if sampled_at >= start_time:
                matching.append(record)
        return matching


def create_app(
    jsonl_path: str | None = None,
    sensor_name: str | None = None,
    store: JsonLinesStore | None = None,
    camera_store: JsonLinesStore | None = None,
) -> Flask:
    jsonl_path = jsonl_path or os.environ.get(
        "JSONL_PATH", "/data/readings.jsonl"
    )
    sensor_name = sensor_name or os.environ.get("SENSOR_NAME", "Raumklima")
    store = store or JsonLinesStore(jsonl_path)
    camera_jsonl_path = os.environ.get(
        "CAMERA_JSONL_PATH",
        str(Path(jsonl_path).with_name("camera-readings.jsonl")),
    )
    camera_store = camera_store or JsonLinesStore(camera_jsonl_path)
    app = Flask(__name__)
    app.config["MAX_CONTENT_LENGTH"] = (
        MAX_IMAGE_BYTES + MAX_MULTIPART_OVERHEAD_BYTES
    )
    app.register_blueprint(camera_api)
    state = ClimateState()
    latest = store.latest()
    if latest is not None and isinstance(latest.get("heater"), dict):
        state.update_heater(latest["heater"])
    app.config["JSONL_PATH"] = jsonl_path
    app.config["CAMERA_JSONL_PATH"] = camera_jsonl_path
    app.config["SENSOR_NAME"] = sensor_name
    app.extensions["climate_state"] = state
    app.extensions["climate_store"] = store
    app.extensions["camera_store"] = camera_store
    app.extensions["client_apis"] = {}
    app.extensions["client_metadata"] = {}
    app.extensions["mdns_discovery"] = None

    @app.get("/")
    def dashboard():
        return render_template("index.html", sensor_name=sensor_name)

    @app.get("/api/v1/status")
    def status():
        latest = store.latest()
        status_data = state.snapshot()
        return jsonify(
            {
                "client": {
                    "clientId": "raspberry-pi-climate",
                    "sensorName": sensor_name,
                    "status": "error" if status_data["lastError"] else (
                        "active" if status_data["lastSuccessAt"] else "waiting"
                    ),
                    "lastSuccessAt": status_data["lastSuccessAt"],
                    "lastError": status_data["lastError"],
                },
                "reading": latest,
                "heater": status_data["heater"] or (
                    latest.get("heater") if latest else None
                ),
            }
        )

    @app.get("/api/v1/clients")
    def clients():
        configured_apis = app.extensions["client_apis"]
        discovery = app.extensions["mdns_discovery"]
        discovered = discovery.snapshot() if discovery is not None else None
        metadata = app.extensions["client_metadata"]
        definitions = list(CLIENT_DEFINITIONS)
        known_ids = {definition["id"] for definition in definitions}
        if discovered is not None:
            for client_id in sorted(set(discovered) - known_ids):
                client_config = metadata.get(client_id, {})
                definitions.append(
                    {
                        "id": client_id,
                        "name": client_config.get("name", client_id),
                        "description": "Automatisch per mDNS erkannt",
                        "fallbackMethods": [
                            {"method": "GET", "path": "/api/v1/status"}
                        ],
                    }
                )

        results = []
        for definition in definitions:
            client_id = definition["id"]
            device_api = configured_apis.get(definition["id"])
            result = {
                **definition,
                "status": "error",
                "data": None,
                "lastError": None,
            }
            if discovered is not None and client_id not in discovered:
                result["status"] = "waiting"
                result["lastError"] = "Client wird aktuell nicht per mDNS gefunden"
                result["methods"] = definition["fallbackMethods"]
                results.append(result)
                continue
            if discovered is not None:
                result["discovery"] = discovered[client_id]
            if device_api is None:
                result["status"] = "discovered" if discovered is not None else "error"
                result["lastError"] = (
                    "Client gefunden, aber API-Zugangsdaten oder "
                    "Serverzertifikat sind nicht eingerichtet"
                    if discovered is not None
                    else "Client API ist nicht konfiguriert"
                )
            else:
                try:
                    data = device_api.read_status()
                    device_status = data.get("client")
                    if not isinstance(device_status, dict):
                        raise RuntimeError(
                            "Client status response has no client object"
                        )
                    result["data"] = data
                    result["status"] = device_status.get("status", "unknown")
                    methods = device_status.get("methods")
                    result["methods"] = (
                        methods if isinstance(methods, list)
                        else definition["fallbackMethods"]
                    )
                    if result["status"] == "error":
                        result["lastError"] = device_status.get(
                            "statusReason", "Gerät meldet einen Fehler"
                        )
                except (OSError, RuntimeError, ValueError) as error:
                    result["lastError"] = str(error)
                    LOG.warning(
                        "Could not read client %s status: %s",
                        definition["id"],
                        error,
                    )
            result.setdefault("methods", definition["fallbackMethods"])
            results.append(result)
        return jsonify({"clients": results})

    @app.post("/api/v1/clients/<client_id>/method")
    def invoke_client_method(client_id: str):
        definition = next(
            (item for item in CLIENT_DEFINITIONS if item["id"] == client_id),
            None,
        )
        discovery = app.extensions["mdns_discovery"]
        discovered = discovery.snapshot() if discovery is not None else None
        if definition is None and (
            discovered is None or client_id not in discovered
        ):
            return jsonify({"error": "Unknown client"}), 404
        if not request.is_json:
            return jsonify({"error": "Content-Type must be application/json"}), 415
        payload = request.get_json(silent=True)
        if not isinstance(payload, dict) or set(payload) - {
            "method",
            "path",
            "body",
        } or not {"method", "path"} <= set(payload):
            return jsonify(
                {"error": "Provide method, path, and optional body"}
            ), 400

        method = payload["method"]
        path = payload["path"]
        body = payload.get("body")
        if not isinstance(method, str) or not isinstance(path, str):
            return jsonify({"error": "method and path must be strings"}), 400
        valid_method = (
            _valid_client_method(client_id, path, body)
            if definition is not None
            else _valid_discovered_client_method(path, body)
        )
        if method != "POST" or not valid_method:
            return jsonify({"error": "Unsupported method, path, or request body"}), 400

        device_api = app.extensions["client_apis"].get(client_id)
        if device_api is None:
            return jsonify({"error": "Client API is not configured"}), 503
        try:
            result = device_api.request(path, method, body)
        except DeviceApiError as error:
            LOG.warning("Client method %s %s failed: %s", method, path, error)
            return jsonify({"error": str(error)}), error.status_code
        except (OSError, RuntimeError, ValueError) as error:
            LOG.warning("Client method %s %s failed: %s", method, path, error)
            return jsonify({"error": str(error)}), 502
        return jsonify(result)

    @app.get("/api/v1/readings")
    def readings():
        try:
            hours = int(request.args.get("hours", "24"))
        except ValueError:
            return jsonify({"error": "hours must be one of 1, 6, 24, 168, or 720"}), 400
        if hours not in GRAPH_RANGES_HOURS:
            return jsonify({"error": "hours must be one of 1, 6, 24, 168, or 720"}), 400

        client_id = request.args.get("clientId", "esp32-relay-01")
        if client_id == "esp32-relay-01":
            selected_store = store
        elif client_id == "homenodes-terrace-cam-01":
            selected_store = camera_store
        else:
            return jsonify({"error": "Unknown clientId"}), 400

        start_time = time.time() - hours * 60 * 60
        return jsonify(
            {
                "hours": hours,
                "retainedRecords": MAX_RECORDS,
                "points": selected_store.since(start_time),
            }
        )

    @app.post("/api/v1/heater/target")
    def set_heater_target():
        if not request.is_json:
            return jsonify({"error": "Content-Type must be application/json"}), 415
        payload = request.get_json(silent=True)
        if not isinstance(payload, dict) or set(payload) != {"targetTemperatureC"}:
            return jsonify(
                {"error": "Provide only targetTemperatureC in the JSON body"}
            ), 400

        target_temperature = payload["targetTemperatureC"]
        if (
            isinstance(target_temperature, bool)
            or not isinstance(target_temperature, (int, float))
            or not math.isfinite(target_temperature)
        ):
            return jsonify({"error": "targetTemperatureC must be a finite number"}), 400
        if not (
            MIN_TARGET_TEMPERATURE_C
            <= target_temperature
            <= MAX_TARGET_TEMPERATURE_C
        ):
            return jsonify(
                {"error": "targetTemperatureC must be between 5 and 35 °C"}
            ), 400

        climate_sensor = app.extensions.get("climate_sensor")
        if climate_sensor is None:
            return jsonify({"error": "ESP32 API is not configured"}), 503
        try:
            heater = climate_sensor.set_target_temperature(float(target_temperature))
        except (OSError, RuntimeError, ValueError) as error:
            LOG.error("Could not update ESP32 heater target: %s", error)
            return jsonify({"error": str(error)}), 502

        state.update_heater(heater)
        return jsonify({"heater": heater})

    return app


def _valid_client_method(
    client_id: str, path: str, body: object
) -> bool:
    if client_id == "esp32-relay-01":
        if path == "/api/v1/relay":
            return (
                isinstance(body, dict)
                and set(body) == {"state"}
                and isinstance(body["state"], str)
                and body["state"] in {"on", "off"}
            )
        if path != "/api/v1/settings" or not isinstance(body, dict):
            return False
        if len(body) != 1:
            return False
        if "targetTemperatureC" in body:
            value = body["targetTemperatureC"]
            return (
                isinstance(value, (int, float))
                and not isinstance(value, bool)
                and math.isfinite(value)
                and MIN_TARGET_TEMPERATURE_C <= value <= MAX_TARGET_TEMPERATURE_C
            )
        return (
            len(body) == 1
            and next(iter(body)) in {"heaterEnabled", "apiLoggingEnabled"}
            and isinstance(next(iter(body.values())), bool)
        )

    if client_id == "homenodes-terrace-cam-01":
        if path == "/api/v1/camera/capture":
            return body is None
        if path == "/api/v1/camera":
            return (
                isinstance(body, dict)
                and set(body) == {"mode"}
                and isinstance(body["mode"], str)
                and body["mode"] in {"off", "auto"}
            )
        if path != "/api/v1/light" or not isinstance(body, dict):
            return False
        if body == {"mode": "off"} or body == {"mode": "auto"}:
            return True
        duration = body.get("durationMinutes")
        return (
            set(body) == {"mode", "durationMinutes"}
            and isinstance(body.get("mode"), str)
            and body["mode"] == "on"
            and isinstance(duration, int)
            and not isinstance(duration, bool)
            and 1 <= duration <= 60
        )
    return False


def _valid_discovered_client_method(path: str, body: object) -> bool:
    if path == "/api/v1/relay":
        return (
            isinstance(body, dict)
            and set(body) == {"state"}
            and isinstance(body["state"], str)
            and body["state"] in {"on", "off"}
        )

    if path == "/api/v1/light":
        if not isinstance(body, dict):
            return False
        if set(body) == {"mode"}:
            return isinstance(body["mode"], str) and body["mode"] in {
                "off", "auto"
            }
        duration = body.get("durationMinutes")
        return (
            set(body) == {"mode", "durationMinutes"}
            and isinstance(body["mode"], str)
            and body["mode"] == "timed"
            and isinstance(duration, int)
            and not isinstance(duration, bool)
            and 1 <= duration <= 1440
        )

    if path == "/api/v1/settings":
        if not isinstance(body, dict):
            return False
        if set(body) == {"autoStartHour", "autoEndHour"}:
            start = body["autoStartHour"]
            end = body["autoEndHour"]
            return (
                isinstance(start, int)
                and not isinstance(start, bool)
                and isinstance(end, int)
                and not isinstance(end, bool)
                and 0 <= start <= 23
                and 0 <= end <= 23
                and start != end
            )
        if set(body) == {"automaticOnDurationMinutes"}:
            duration = body["automaticOnDurationMinutes"]
            return (
                isinstance(duration, int)
                and not isinstance(duration, bool)
                and 1 <= duration <= 1440
            )
        if set(body) == {"targetTemperatureC"}:
            target = body["targetTemperatureC"]
            return (
                isinstance(target, (int, float))
                and not isinstance(target, bool)
                and math.isfinite(target)
                and MIN_TARGET_TEMPERATURE_C
                <= target
                <= MAX_TARGET_TEMPERATURE_C
            )
        return (
            len(body) == 1
            and next(iter(body)) in {"heaterEnabled", "apiLoggingEnabled"}
            and isinstance(next(iter(body.values())), bool)
        )

    if path == "/api/v1/camera":
        return (
            isinstance(body, dict)
            and set(body) == {"mode"}
            and isinstance(body["mode"], str)
            and body["mode"] in {"off", "auto"}
        )
    if path == "/api/v1/camera/capture":
        return body is None
    return False


def run_sensor_loop(
    sensor: Sensor,
    store: JsonLinesStore,
    state: ClimateState,
    interval_seconds: float,
    stop_event: threading.Event,
) -> None:
    next_sample_at = time.monotonic()
    while not stop_event.is_set():
        try:
            measurement = sensor.read()
            temperature_c = measurement["temperatureC"]
            humidity_percent = measurement["humidityPercent"]
            battery_voltage_v = measurement.get("batteryVoltageV")
            heater = measurement["heater"]
            if (
                isinstance(temperature_c, bool)
                or not isinstance(temperature_c, (int, float))
                or isinstance(humidity_percent, bool)
                or not isinstance(humidity_percent, (int, float))
                or (
                    battery_voltage_v is not None
                    and (
                        isinstance(battery_voltage_v, bool)
                        or not isinstance(battery_voltage_v, (int, float))
                        or not math.isfinite(battery_voltage_v)
                    )
                )
                or not isinstance(heater, dict)
            ):
                raise RuntimeError("ESP32 returned an invalid climate or battery status")
            sampled_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
            store.append(
                {
                    "sampledAt": sampled_at,
                    "temperatureC": temperature_c,
                    "humidityPercent": humidity_percent,
                    "batteryVoltageV": battery_voltage_v,
                    "heater": heater,
                }
            )
            state.record_success(sampled_at, heater)
            LOG.info(
                "Recorded temperature %.2f C and humidity %.2f%% at %s",
                temperature_c,
                humidity_percent,
                sampled_at,
            )
        except (OSError, RuntimeError, ValueError) as error:
            message = str(error)
            state.record_error(message)
            LOG.error("Climate sampling failed: %s", message)

        next_sample_at += interval_seconds
        delay = max(0.0, next_sample_at - time.monotonic())
        if stop_event.wait(delay):
            return


def run_camera_sensor_loop(
    camera_api_client: Esp32CameraApi,
    store: JsonLinesStore,
    interval_seconds: float,
    stop_event: threading.Event,
) -> None:
    next_sample_at = time.monotonic()
    while not stop_event.is_set():
        try:
            measurement = decode_environment_status(camera_api_client.read_status())
            sampled_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
            store.append(
                {
                    "sampledAt": sampled_at,
                    "temperatureC": measurement["temperatureC"],
                    "humidityPercent": measurement["humidityPercent"],
                    "batteryVoltageV": None,
                }
            )
            LOG.info(
                "Recorded terrace temperature %.2f C and humidity %.2f%% at %s",
                measurement["temperatureC"],
                measurement["humidityPercent"],
                sampled_at,
            )
        except (OSError, RuntimeError, ValueError) as error:
            LOG.error("Terrace-camera sampling failed: %s", error)

        next_sample_at += interval_seconds
        delay = max(0.0, next_sample_at - time.monotonic())
        if stop_event.wait(delay):
            return


def _configure_legacy_client(
    app: Flask,
    status_url_name: str,
    username_name: str,
    password_name: str,
    certificate_name: str,
    default_client_id: str,
    default_certificate_path: str,
    client_type: str,
) -> object | None:
    status_url = os.environ.get(
        status_url_name,
        f"https://{default_client_id}.local/api/v1/status",
    )
    username = os.environ.get(username_name, "")
    password = os.environ.get(password_name, "")
    if not username and not password:
        LOG.info(
            "No credentials configured for %s; it will be listed when discovered",
            default_client_id,
        )
        return None
    if not username or not password:
        raise SystemExit(
            f"Both {username_name} and {password_name} are required "
            f"to connect to {default_client_id}"
        )

    parsed_url = urlsplit(status_url)
    client_id = client_id_from_hostname(parsed_url.hostname or "")
    if (
        parsed_url.scheme != "https"
        or parsed_url.path.rstrip("/") != "/api/v1/status"
        or parsed_url.query
        or parsed_url.fragment
        or client_id is None
    ):
        raise SystemExit(
            f"{status_url_name} must be an HTTPS mDNS hostname ending "
            "in /api/v1/status"
        )

    certificate_path = os.environ.get(
        certificate_name, default_certificate_path
    )
    if client_type == "climate":
        device_api = Esp32ClimateApi(
            status_url=status_url,
            username=username,
            password=password,
            ca_certificate_path=certificate_path,
        )
        app.extensions["climate_sensor"] = device_api
    elif client_type == "camera":
        device_api = Esp32CameraApi(
            status_url=status_url,
            username=username,
            password=password,
            ca_certificate_path=certificate_path,
        )
    else:
        raise ValueError(f"Unknown legacy ESP32 client type: {client_type}")

    app.extensions["client_apis"][client_id] = device_api
    if client_id not in {item["id"] for item in CLIENT_DEFINITIONS}:
        app.extensions["client_metadata"][client_id] = {"name": client_id}
    return device_api


def _load_extra_client_apis(app: Flask) -> None:
    config_path = Path(
        os.environ.get("CLIENTS_CONFIG_PATH", "/config/clients.json")
    )
    if not config_path.exists():
        LOG.info("No additional per-client credentials file at %s", config_path)
        return
    try:
        configurations = json.loads(config_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise SystemExit(
            f"Could not read per-client configuration {config_path}: {error}"
        ) from error
    if not isinstance(configurations, dict):
        raise SystemExit(f"{config_path} must contain a JSON object")

    certificate_directory = Path(
        os.environ.get("CLIENT_CERT_DIR", "/certs/clients")
    )
    reserved_ids = {item["id"] for item in CLIENT_DEFINITIONS}
    for client_id, configuration in configurations.items():
        if (
            not isinstance(client_id, str)
            or not CLIENT_ID_PATTERN.fullmatch(client_id)
            or client_id in reserved_ids
            or not isinstance(configuration, dict)
        ):
            raise SystemExit(
                f"{config_path} contains an invalid or reserved client ID"
            )
        username = configuration.get("apiUser")
        password = configuration.get("apiPassword")
        name = configuration.get("name", client_id)
        if (
            not isinstance(username, str)
            or not username
            or not isinstance(password, str)
            or not password
            or not isinstance(name, str)
            or not name
        ):
            raise SystemExit(
                f"Client {client_id} needs non-empty name, apiUser and apiPassword"
            )

        app.extensions["client_metadata"][client_id] = {"name": name}
        certificate_path = certificate_directory / f"{client_id}.pem"
        if not certificate_path.is_file():
            raise SystemExit(
                f"Missing trusted public certificate for {client_id}: "
                f"{certificate_path}"
            )
        try:
            device_api = Esp32DiscoveredApi(
                client_id,
                username,
                password,
                str(certificate_path),
            )
        except (OSError, ValueError) as error:
            raise SystemExit(
                f"Could not configure discovered client {client_id}: {error}"
            ) from error
        app.extensions["client_apis"][client_id] = device_api


def main() -> None:
    logging.basicConfig(
        level=os.environ.get("LOG_LEVEL", "INFO").upper(),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    jsonl_path = os.environ.get("JSONL_PATH", "/data/readings.jsonl")
    try:
        interval_seconds = float(
            os.environ.get("SAMPLE_INTERVAL_SECONDS", "60")
        )
    except ValueError as error:
        raise SystemExit("SAMPLE_INTERVAL_SECONDS must be a positive number") from error
    if interval_seconds <= 0:
        raise SystemExit("SAMPLE_INTERVAL_SECONDS must be a positive number")

    app = create_app(jsonl_path)
    state = app.extensions["climate_state"]
    store = app.extensions["climate_store"]
    sensor = _configure_legacy_client(
        app,
        "ESP32_STATUS_URL",
        "ESP32_API_USER",
        "ESP32_API_PASSWORD",
        "ESP32_CA_CERT",
        "esp32-relay-01",
        "/certs/esp32-relay-cert.pem",
        "climate",
    )
    _configure_legacy_client(
        app,
        "CAMERA_STATUS_URL",
        "CAMERA_API_USER",
        "CAMERA_API_PASSWORD",
        "CAMERA_CA_CERT",
        "homenodes-terrace-cam-01",
        "/certs/homenodes-terrace-cam-cert.pem",
        "camera",
    )
    _load_extra_client_apis(app)

    discovery = MdnsClientDiscovery()
    try:
        discovery.start()
    except OSError:
        LOG.exception("Could not start mDNS discovery")
    app.extensions["mdns_discovery"] = discovery

    stop_event = threading.Event()
    samplers = []
    if isinstance(sensor, Esp32ClimateApi):
        samplers.append(
            threading.Thread(
                target=run_sensor_loop,
                args=(sensor, store, state, interval_seconds, stop_event),
                name="climate-sampler",
                daemon=True,
            )
        )
    camera_api_client = app.extensions["client_apis"].get(
        "homenodes-terrace-cam-01"
    )
    if isinstance(camera_api_client, Esp32CameraApi):
        samplers.append(
            threading.Thread(
                target=run_camera_sensor_loop,
                args=(
                    camera_api_client,
                    app.extensions["camera_store"],
                    interval_seconds,
                    stop_event,
                ),
                name="terrace-camera-sampler",
                daemon=True,
            )
        )
    for sampler in samplers:
        sampler.start()
    bind_host = os.environ.get("APP_BIND_HOST", "0.0.0.0")
    LOG.info(
        "Starting climate dashboard on %s:8000",
        bind_host,
    )
    try:
        serve(app, host=bind_host, port=8000, threads=4)
    finally:
        stop_event.set()
        for sampler in samplers:
            sampler.join(timeout=interval_seconds + 1)
        discovery.close()


if __name__ == "__main__":
    main()
