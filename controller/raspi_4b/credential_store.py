from __future__ import annotations

import base64
import copy
import json
import os
import secrets
import tempfile
import threading
from pathlib import Path
from typing import Any

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.scrypt import Scrypt


FORMAT_VERSION = 1
MIN_PASSPHRASE_LENGTH = 16
MIN_REFRESH_INTERVAL_SECONDS = 15
MAX_REFRESH_INTERVAL_SECONDS = 3600
DEFAULT_REFRESH_INTERVAL_SECONDS = 60
DEFAULT_VALUE_VISIBILITY = "on"
DEFAULT_VALUE_GRAPH_ENTRIES = 100
MIN_VALUE_GRAPH_ENTRIES = 10
MAX_VALUE_GRAPH_ENTRIES = 1000
DEFAULT_VALUE_WIDTH_PERCENT = 50
VALUE_WIDTH_OPTIONS = (25, 50, 100)
VALUE_VISIBILITY_OPTIONS = ("off", "on", "graph", "table")
ACTUATOR_VISIBILITY_OPTIONS = ("visible", "settingsOnly")
KDF_SALT_BYTES = 16
GCM_NONCE_BYTES = 12
KDF_N = 2**15
KDF_R = 8
KDF_P = 1
ASSOCIATED_DATA = b"homenodes-raspi-4b-state-v1"


class InvalidPassphrase(ValueError):
    pass


class EncryptedStateError(RuntimeError):
    pass


class EncryptedStateStore:
    def __init__(self, file_path: str | Path) -> None:
        self.path = Path(file_path)
        self._lock = threading.RLock()
        self._salt: bytes | None = None
        self._key: bytearray | None = None
        self._state: dict[str, Any] | None = None

    @property
    def is_unlocked(self) -> bool:
        with self._lock:
            return self._key is not None and self._state is not None

    @property
    def is_initialized(self) -> bool:
        return self.path.is_file()

    def initialize(
        self,
        passphrase: str,
    ) -> None:
        self._validate_passphrase(passphrase)
        with self._lock:
            if self.path.exists():
                raise FileExistsError("Encrypted controller state already exists")
            salt = secrets.token_bytes(KDF_SALT_BYTES)
            key = self._derive_key(passphrase, salt)
            state = {
                "clients": {},
                "statuses": {},
            }
            try:
                self._write_encrypted_state(key, salt, state)
            except OSError:
                self._clear_key(key)
                raise
            self._salt = salt
            self._key = key
            self._state = state

    def unlock(self, passphrase: str) -> None:
        if not isinstance(passphrase, str) or not passphrase:
            raise InvalidPassphrase("Master-Passphrase fehlt")
        with self._lock:
            try:
                envelope = json.loads(self.path.read_text(encoding="utf-8"))
                if (
                    not isinstance(envelope, dict)
                    or envelope.get("version") != FORMAT_VERSION
                ):
                    raise EncryptedStateError(
                        "Unsupported encrypted controller state format"
                    )
                salt = base64.b64decode(envelope["salt"], validate=True)
                nonce = base64.b64decode(envelope["nonce"], validate=True)
                ciphertext = base64.b64decode(
                    envelope["ciphertext"], validate=True
                )
            except (
                OSError,
                UnicodeDecodeError,
                json.JSONDecodeError,
                KeyError,
                TypeError,
                ValueError,
            ) as error:
                if isinstance(error, EncryptedStateError):
                    raise
                raise EncryptedStateError(
                    f"Could not read encrypted controller state: {error}"
                ) from error
            if (
                len(salt) != KDF_SALT_BYTES
                or len(nonce) != GCM_NONCE_BYTES
                or len(ciphertext) < 16
            ):
                raise EncryptedStateError(
                    "Encrypted controller state has invalid field lengths"
                )

            key = self._derive_key(passphrase, salt)
            try:
                plaintext = AESGCM(bytes(key)).decrypt(
                    nonce, ciphertext, ASSOCIATED_DATA
                )
            except InvalidTag as error:
                self._clear_key(key)
                raise InvalidPassphrase(
                    "Master-Passphrase ist falsch oder Datei beschädigt"
                ) from error
            try:
                state = json.loads(plaintext)
            except (UnicodeDecodeError, json.JSONDecodeError) as error:
                self._clear_key(key)
                raise EncryptedStateError(
                    "Decrypted controller state is invalid"
                ) from error
            try:
                self._validate_state(state)
            except EncryptedStateError:
                self._clear_key(key)
                raise
            self._salt = salt
            self._key = key
            self._state = state

    def lock(self) -> None:
        with self._lock:
            if self._key is not None:
                self._clear_key(self._key)
            self._key = None
            self._salt = None
            self._state = None

    def ensure_clients(self, client_ids: list[str]) -> None:
        with self._lock:
            state = self._require_state()
            updated_state = dict(state)
            clients = {
                client_id: dict(settings)
                for client_id, settings in state.get("clients", {}).items()
            }
            legacy_user = state.get("apiUser")
            legacy_password = state.get("apiPassword")
            changed = "clients" not in state
            for client_id in client_ids:
                if client_id not in clients:
                    clients[client_id] = {}
                    changed = True
                settings = clients[client_id]
                if "refreshIntervalSeconds" not in settings:
                    settings["refreshIntervalSeconds"] = (
                        DEFAULT_REFRESH_INTERVAL_SECONDS
                    )
                    changed = True
                if (
                    isinstance(legacy_user, str)
                    and isinstance(legacy_password, str)
                    and "apiUser" not in settings
                    and "apiPassword" not in settings
                ):
                    settings["apiUser"] = legacy_user
                    settings["apiPassword"] = legacy_password
                    changed = True

            if (
                isinstance(legacy_user, str)
                and isinstance(legacy_password, str)
                and client_ids
            ):
                updated_state.pop("apiUser", None)
                updated_state.pop("apiPassword", None)
                changed = True
            if changed:
                updated_state["clients"] = clients
                self._persist_state(updated_state)
                self._state = updated_state

    def client_settings(self, client_id: str) -> dict[str, Any]:
        with self._lock:
            state = self._require_state()
            settings = state.get("clients", {}).get(client_id, {})
            return {
                "credentialConfigured": (
                    isinstance(settings.get("apiUser"), str)
                    and bool(settings["apiUser"])
                    and isinstance(settings.get("apiPassword"), str)
                    and bool(settings["apiPassword"])
                ),
                "refreshIntervalSeconds": settings.get(
                    "refreshIntervalSeconds", DEFAULT_REFRESH_INTERVAL_SECONDS
                ),
            }

    def client_credentials(self, client_id: str) -> tuple[str, str] | None:
        with self._lock:
            state = self._require_state()
            settings = state.get("clients", {}).get(client_id, {})
            api_user = settings.get("apiUser")
            api_password = settings.get("apiPassword")
            if not isinstance(api_user, str) or not isinstance(api_password, str):
                return None
            return api_user, api_password

    def update_client_settings(
        self,
        client_id: str,
        api_user: str | None,
        api_password: str | None,
        refresh_interval_seconds: int,
    ) -> None:
        credentials_unchanged = (
            api_user in (None, "") and api_password in (None, "")
        )
        if (
            (
                not credentials_unchanged
                and (
                    not isinstance(api_user, str)
                    or not api_user.strip()
                    or ":" in api_user
                    or not isinstance(api_password, str)
                    or not api_password
                )
            )
            or isinstance(refresh_interval_seconds, bool)
            or not isinstance(refresh_interval_seconds, int)
            or not MIN_REFRESH_INTERVAL_SECONDS
            <= refresh_interval_seconds
            <= MAX_REFRESH_INTERVAL_SECONDS
        ):
            raise ValueError(
                "API-Zugangsdaten oder Aktualisierungsintervall sind ungültig"
            )
        with self._lock:
            state = self._require_state()
            updated_state = dict(state)
            clients = {
                key: dict(settings)
                for key, settings in state.get("clients", {}).items()
            }
            settings = clients.get(client_id, {})
            if not credentials_unchanged:
                settings["apiUser"] = api_user
                settings["apiPassword"] = api_password
            settings["refreshIntervalSeconds"] = refresh_interval_seconds
            clients[client_id] = settings
            updated_state["clients"] = clients
            updated_state.pop("apiUser", None)
            updated_state.pop("apiPassword", None)
            self._persist_state(updated_state)
            self._state = updated_state

    def statuses(self) -> dict[str, dict[str, Any]]:
        with self._lock:
            state = self._require_state()
            return {
                client_id: dict(status)
                for client_id, status in state["statuses"].items()
            }

    def value_settings(
        self,
        client_id: str,
        sensor_id: str,
        value_name: str,
    ) -> dict[str, Any]:
        with self._lock:
            state = self._require_state()
            return dict(
                state.get("valueSettings", {})
                .get(client_id, {})
                .get(sensor_id, {})
                .get(
                    value_name,
                    {
                        "visibility": DEFAULT_VALUE_VISIBILITY,
                        "maxEntries": DEFAULT_VALUE_GRAPH_ENTRIES,
                        "widthPercent": DEFAULT_VALUE_WIDTH_PERCENT,
                    },
                )
            )

    def configured_value_settings(
        self,
        client_id: str | None = None,
    ) -> list[dict[str, Any]]:
        with self._lock:
            state = self._require_state()
            result = []
            for configured_client_id, sensors in state.get(
                "valueSettings", {}
            ).items():
                if client_id is not None and configured_client_id != client_id:
                    continue
                for sensor_id, values in sensors.items():
                    for value_name, settings in values.items():
                        result.append(
                            {
                                "clientId": configured_client_id,
                                "sensorId": sensor_id,
                                "valueName": value_name,
                                **settings,
                            }
                        )
            return result

    def value_history(
        self,
        client_id: str,
        sensor_id: str,
        value_name: str,
    ) -> list[dict[str, Any]]:
        with self._lock:
            state = self._require_state()
            history = (
                state.get("valueHistory", {})
                .get(client_id, {})
                .get(sensor_id, {})
                .get(value_name, [])
            )
            return [dict(entry) for entry in history]

    def actuator_visibility(
        self,
        client_id: str,
        actuator_id: str,
        field_id: str,
    ) -> str:
        with self._lock:
            state = self._require_state()
            return (
                state.get("actuatorVisibility", {})
                .get(client_id, {})
                .get(actuator_id, {})
                .get(field_id, "visible")
            )

    def update_actuator_visibility(
        self,
        client_id: str,
        actuator_id: str,
        field_id: str,
        visibility: str,
    ) -> None:
        if (
            not isinstance(actuator_id, str)
            or not actuator_id
            or len(actuator_id) > 128
            or not isinstance(field_id, str)
            or not field_id
            or len(field_id) > 128
            or visibility not in ACTUATOR_VISIBILITY_OPTIONS
        ):
            raise ValueError("Aktor-Sichtbarkeit ist ungültig")
        with self._lock:
            state = self._require_state()
            updated_state = dict(state)
            actuator_visibility = copy.deepcopy(
                state.get("actuatorVisibility", {})
            )
            actuator_visibility.setdefault(client_id, {}).setdefault(
                actuator_id, {}
            )[field_id] = visibility
            updated_state["actuatorVisibility"] = actuator_visibility
            self._persist_state(updated_state)
            self._state = updated_state

    def update_value_settings(
        self,
        client_id: str,
        sensor_id: str,
        sensor_name: str,
        value_name: str,
        value_type: str,
        visibility: str,
        max_entries: int,
        width_percent: int,
    ) -> str:
        if (
            not isinstance(sensor_id, str)
            or not sensor_id
            or len(sensor_id) > 128
            or not isinstance(sensor_name, str)
            or not sensor_name
            or len(sensor_name) > 128
            or not isinstance(value_name, str)
            or not value_name
            or len(value_name) > 128
            or not isinstance(value_type, str)
            or not value_type
            or len(value_type) > 40
            or not isinstance(visibility, str)
            or visibility not in (*VALUE_VISIBILITY_OPTIONS, "delete")
            or isinstance(max_entries, bool)
            or not isinstance(max_entries, int)
            or not MIN_VALUE_GRAPH_ENTRIES
            <= max_entries
            <= MAX_VALUE_GRAPH_ENTRIES
            or isinstance(width_percent, bool)
            or width_percent not in VALUE_WIDTH_OPTIONS
        ):
            raise ValueError("Value-Einstellungen sind ungültig")

        with self._lock:
            state = self._require_state()
            updated_state = dict(state)
            value_settings = copy.deepcopy(state.get("valueSettings", {}))
            value_history = copy.deepcopy(state.get("valueHistory", {}))
            persisted_visibility = (
                "off" if visibility == "delete" else visibility
            )
            settings = {
                "sensorName": sensor_name,
                "valueType": value_type,
                "visibility": persisted_visibility,
                "maxEntries": max_entries,
                "widthPercent": width_percent,
            }
            value_settings.setdefault(client_id, {}).setdefault(
                sensor_id, {}
            )[value_name] = settings

            history = (
                value_history.setdefault(client_id, {})
                .setdefault(sensor_id, {})
                .get(value_name, [])
            )
            if visibility == "delete":
                value_history[client_id][sensor_id].pop(value_name, None)
            elif len(history) > max_entries:
                value_history[client_id][sensor_id][value_name] = history[
                    -max_entries:
                ]

            updated_state["valueSettings"] = value_settings
            if value_history:
                updated_state["valueHistory"] = value_history
            else:
                updated_state.pop("valueHistory", None)
            self._persist_state(updated_state)
            self._state = updated_state
            return persisted_visibility

    def record_status(
        self,
        client_id: str,
        data: dict[str, Any] | None,
        error: str | None,
        sampled_at: str,
    ) -> None:
        with self._lock:
            state = self._require_state()
            updated_state = dict(state)
            statuses = dict(state["statuses"])
            previous = statuses.get(client_id, {})
            entry: dict[str, Any] = {
                "lastAttemptAt": sampled_at,
                "lastError": error,
                "data": previous.get("data"),
                "lastSuccessAt": previous.get("lastSuccessAt"),
            }
            if data is not None:
                entry["data"] = data
                entry["lastSuccessAt"] = sampled_at
            statuses[client_id] = entry
            updated_state["statuses"] = statuses
            if data is not None:
                self._record_value_history(
                    updated_state,
                    client_id,
                    data,
                    sampled_at,
                )
            self._persist_state(updated_state)
            self._state = updated_state

    def update_status_data(
        self,
        client_id: str,
        data: dict[str, Any],
        sampled_at: str,
    ) -> None:
        with self._lock:
            state = self._require_state()
            updated_state = dict(state)
            statuses = dict(state["statuses"])
            statuses[client_id] = {
                "lastAttemptAt": sampled_at,
                "lastError": None,
                "data": data,
                "lastSuccessAt": sampled_at,
            }
            updated_state["statuses"] = statuses
            self._persist_state(updated_state)
            self._state = updated_state

    @staticmethod
    def _record_value_history(
        state: dict[str, Any],
        client_id: str,
        data: dict[str, Any],
        sampled_at: str,
    ) -> None:
        settings_by_sensor = state.get("valueSettings", {}).get(client_id, {})
        if not settings_by_sensor:
            return
        sensors = data.get("sensors")
        if not isinstance(sensors, list):
            return
        value_history = copy.deepcopy(state.get("valueHistory", {}))
        for sensor in sensors:
            if not isinstance(sensor, dict):
                continue
            sensor_id = sensor.get("id")
            values = sensor.get("values")
            if not isinstance(sensor_id, str) or not isinstance(values, list):
                continue
            sensor_settings = settings_by_sensor.get(sensor_id, {})
            for value in values:
                if not isinstance(value, dict):
                    continue
                value_name = value.get("name")
                sampled_value = value.get("value")
                if (
                    not isinstance(value_name, str)
                    or not isinstance(sampled_value, (str, int, float, bool))
                ):
                    continue
                settings = sensor_settings.get(value_name, {})
                if settings.get("visibility") not in ("graph", "table"):
                    continue
                entries = (
                    value_history.setdefault(client_id, {})
                    .setdefault(sensor_id, {})
                    .setdefault(value_name, [])
                )
                entries.append(
                    {
                        "sampledAt": sampled_at,
                        "value": sampled_value,
                    }
                )
                max_entries = settings.get(
                    "maxEntries", DEFAULT_VALUE_GRAPH_ENTRIES
                )
                if len(entries) > max_entries:
                    del entries[:-max_entries]
        if value_history:
            state["valueHistory"] = value_history

    def _require_state(self) -> dict[str, Any]:
        if self._key is None or self._salt is None or self._state is None:
            raise RuntimeError("Controller is locked")
        return self._state

    @staticmethod
    def _validate_passphrase(passphrase: str) -> None:
        if (
            not isinstance(passphrase, str)
            or len(passphrase) < MIN_PASSPHRASE_LENGTH
        ):
            raise ValueError(
                f"Master-Passphrase muss mindestens "
                f"{MIN_PASSPHRASE_LENGTH} Zeichen lang sein"
            )

    @staticmethod
    def _validate_state(state: object) -> None:
        if (
            not isinstance(state, dict)
            or not isinstance(state.get("statuses"), dict)
            or not isinstance(state.get("clients", {}), dict)
        ):
            raise EncryptedStateError(
                "Decrypted controller state has an invalid structure"
            )
        has_legacy_credentials = (
            "apiUser" in state or "apiPassword" in state
        )
        if has_legacy_credentials and (
            not isinstance(state.get("apiUser"), str)
            or not state["apiUser"]
            or not isinstance(state.get("apiPassword"), str)
            or not state["apiPassword"]
        ):
            raise EncryptedStateError(
                "Decrypted controller state has invalid legacy credentials"
            )
        for settings in state.get("clients", {}).values():
            if (
                not isinstance(settings, dict)
                or (
                    ("apiUser" in settings) != ("apiPassword" in settings)
                )
                or (
                    "apiUser" in settings
                    and (
                        not isinstance(settings.get("apiUser"), str)
                        or not settings["apiUser"]
                        or not isinstance(settings.get("apiPassword"), str)
                        or not settings["apiPassword"]
                    )
                )
                or (
                    "refreshIntervalSeconds" in settings
                    and (
                        isinstance(settings["refreshIntervalSeconds"], bool)
                        or not isinstance(settings["refreshIntervalSeconds"], int)
                        or not MIN_REFRESH_INTERVAL_SECONDS
                        <= settings["refreshIntervalSeconds"]
                        <= MAX_REFRESH_INTERVAL_SECONDS
                    )
                )
            ):
                raise EncryptedStateError(
                    "Decrypted controller state has invalid client settings"
                )
        value_settings = state.get("valueSettings", {})
        value_history = state.get("valueHistory", {})
        actuator_visibility = state.get("actuatorVisibility", {})
        if (
            not isinstance(value_settings, dict)
            or not isinstance(value_history, dict)
            or not isinstance(actuator_visibility, dict)
        ):
            raise EncryptedStateError(
                "Decrypted controller state has invalid value settings"
            )
        for sensors in value_settings.values():
            if not isinstance(sensors, dict):
                raise EncryptedStateError(
                    "Decrypted controller state has invalid value settings"
                )
            for values in sensors.values():
                if not isinstance(values, dict):
                    raise EncryptedStateError(
                        "Decrypted controller state has invalid value settings"
                    )
                for settings in values.values():
                    if (
                        not isinstance(settings, dict)
                        or not isinstance(settings.get("sensorName"), str)
                        or not isinstance(settings.get("valueType"), str)
                        or settings.get("visibility")
                        not in VALUE_VISIBILITY_OPTIONS
                        or isinstance(settings.get("maxEntries"), bool)
                        or not isinstance(settings.get("maxEntries"), int)
                        or not MIN_VALUE_GRAPH_ENTRIES
                        <= settings["maxEntries"]
                        <= MAX_VALUE_GRAPH_ENTRIES
                        or isinstance(settings.get("widthPercent"), bool)
                        or settings.get("widthPercent") not in VALUE_WIDTH_OPTIONS
                    ):
                        raise EncryptedStateError(
                            "Decrypted controller state has invalid value settings"
                        )
        for sensors in value_history.values():
            if not isinstance(sensors, dict):
                raise EncryptedStateError(
                    "Decrypted controller state has invalid value history"
                )
            for values in sensors.values():
                if not isinstance(values, dict):
                    raise EncryptedStateError(
                        "Decrypted controller state has invalid value history"
                    )
                for entries in values.values():
                    if not isinstance(entries, list) or not all(
                        isinstance(entry, dict)
                        and isinstance(entry.get("sampledAt"), str)
                        and isinstance(
                            entry.get("value"),
                            (str, int, float, bool),
                        )
                        for entry in entries
                    ):
                        raise EncryptedStateError(
                            "Decrypted controller state has invalid value history"
                        )
        for actuators in actuator_visibility.values():
            if not isinstance(actuators, dict):
                raise EncryptedStateError(
                    "Decrypted controller state has invalid actuator visibility"
                )
            for fields in actuators.values():
                if (
                    not isinstance(fields, dict)
                    or any(
                        visibility not in ACTUATOR_VISIBILITY_OPTIONS
                        for visibility in fields.values()
                    )
                ):
                    raise EncryptedStateError(
                        "Decrypted controller state has invalid actuator visibility"
                    )

    @staticmethod
    def _derive_key(passphrase: str, salt: bytes) -> bytearray:
        return bytearray(
            Scrypt(
                salt=salt,
                length=32,
                n=KDF_N,
                r=KDF_R,
                p=KDF_P,
            ).derive(passphrase.encode("utf-8"))
        )

    @staticmethod
    def _clear_key(key: bytearray | bytes) -> None:
        if isinstance(key, bytearray):
            for index in range(len(key)):
                key[index] = 0

    def _persist_state(self, state: dict[str, Any]) -> None:
        self._require_state()
        key = bytes(self._key)
        self._write_encrypted_state(key, self._salt, state)

    def _write_encrypted_state(
        self,
        key: bytes | bytearray,
        salt: bytes,
        state: dict[str, Any],
    ) -> None:
        nonce = secrets.token_bytes(GCM_NONCE_BYTES)
        plaintext = json.dumps(
            state,
            ensure_ascii=False,
            separators=(",", ":"),
            allow_nan=False,
        ).encode("utf-8")
        ciphertext = AESGCM(bytes(key)).encrypt(
            nonce, plaintext, ASSOCIATED_DATA
        )
        envelope = json.dumps(
            {
                "version": FORMAT_VERSION,
                "salt": base64.b64encode(salt).decode("ascii"),
                "nonce": base64.b64encode(nonce).decode("ascii"),
                "ciphertext": base64.b64encode(ciphertext).decode("ascii"),
            },
            separators=(",", ":"),
        ).encode("ascii")

        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        temporary_path: str | None = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="wb",
                prefix=".controller-state-",
                dir=self.path.parent,
                delete=False,
            ) as temporary_file:
                temporary_path = temporary_file.name
                os.chmod(temporary_path, 0o600)
                temporary_file.write(envelope)
                temporary_file.flush()
                os.fsync(temporary_file.fileno())
            os.replace(temporary_path, self.path)
            temporary_path = None
            os.chmod(self.path, 0o600)
        finally:
            if temporary_path is not None and os.path.exists(temporary_path):
                os.unlink(temporary_path)
