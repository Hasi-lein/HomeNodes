from __future__ import annotations

import logging
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Protocol

from client_discovery import CLIENT_ID_PATTERN
from credential_store import EncryptedStateStore
from device_client import DeviceApiError, read_client_status


LOG = logging.getLogger("homenodes.raspi_4b.status")


class Discovery(Protocol):
    def snapshot(self) -> dict[str, dict[str, object]]: ...


StatusReader = Callable[
    [str, str, int, list[str], str, str, str],
    dict[str, object],
]


class ClientStatusService:
    def __init__(
        self,
        discovery: Discovery | None,
        certificate_directory: str | Path,
        state_store: EncryptedStateStore,
        status_reader: StatusReader = read_client_status,
    ) -> None:
        self.discovery = discovery
        self.certificate_directory = Path(certificate_directory)
        self.state_store = state_store
        self.status_reader = status_reader
        self._lock = threading.Lock()
        self._stop_event: threading.Event | None = None
        self._thread: threading.Thread | None = None

    @property
    def is_running(self) -> bool:
        with self._lock:
            return self._thread is not None and self._thread.is_alive()

    def start(self) -> None:
        with self._lock:
            if not self.state_store.is_unlocked:
                raise RuntimeError("Cannot start status service while locked")
            if self._thread is not None and self._thread.is_alive():
                return
            self._stop_event = threading.Event()
            self._thread = threading.Thread(
                target=self._run,
                args=(self._stop_event,),
                name="client-status-poller",
                daemon=True,
            )
            self._thread.start()
        LOG.info("Client status polling started")

    def stop(self) -> None:
        with self._lock:
            stop_event = self._stop_event
            thread = self._thread
            if stop_event is not None:
                stop_event.set()
        if thread is not None and thread.is_alive():
            thread.join(timeout=7)
            if thread.is_alive():
                raise RuntimeError("Client status polling did not stop in time")
        with self._lock:
            self._thread = None
            self._stop_event = None
        LOG.info("Client status polling stopped")

    def poll_once(self, stop_event: threading.Event | None = None) -> None:
        if not self.state_store.is_unlocked:
            return
        if self.discovery is None:
            return
        discovered = self.discovery.snapshot()
        client_ids = [
            client_id
            for client_id in discovered
            if isinstance(client_id, str)
            and CLIENT_ID_PATTERN.fullmatch(client_id)
        ]
        self.state_store.ensure_clients(client_ids)
        for client_id, details in sorted(discovered.items()):
            if (
                not self.state_store.is_unlocked
                or (stop_event is not None and stop_event.is_set())
            ):
                return
            if (
                not isinstance(client_id, str)
                or not CLIENT_ID_PATTERN.fullmatch(client_id)
            ):
                continue
            credentials = self.state_store.client_credentials(client_id)
            if credentials is None:
                continue
            self._poll_client(client_id, details, credentials)

    def _poll_client(
        self,
        client_id: str,
        details: dict[str, object],
        credentials: tuple[str, str],
    ) -> None:
        api_user, api_password = credentials
        sampled_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
        certificate_path = self.certificate_directory / f"{client_id}.pem"
        if not certificate_path.is_file():
            self.state_store.record_status(
                client_id,
                None,
                "Client-Zertifikat wurde noch nicht hinterlegt",
                sampled_at,
            )
            return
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
            self.state_store.record_status(
                client_id,
                None,
                "Ungültige mDNS-Dienstinformationen",
                sampled_at,
            )
            return
        try:
            data = self.status_reader(
                client_id,
                hostname,
                port,
                addresses,
                str(certificate_path),
                api_user,
                api_password,
            )
        except (DeviceApiError, OSError, RuntimeError, ValueError) as error:
            self.state_store.record_status(
                client_id,
                None,
                str(error),
                sampled_at,
            )
            LOG.warning(
                "Could not read status from %s: %s",
                client_id,
                error,
            )
        else:
            self.state_store.record_status(
                client_id,
                data,
                None,
                sampled_at,
            )

    def _run(self, stop_event: threading.Event) -> None:
        next_poll: dict[str, tuple[float, int]] = {}
        while not stop_event.is_set():
            if not self.state_store.is_unlocked or self.discovery is None:
                next_poll.clear()
            else:
                try:
                    discovered = self.discovery.snapshot()
                    client_ids = [
                        client_id
                        for client_id in discovered
                        if isinstance(client_id, str)
                        and CLIENT_ID_PATTERN.fullmatch(client_id)
                    ]
                    self.state_store.ensure_clients(client_ids)
                    now = time.monotonic()
                    present_ids = set(client_ids)
                    next_poll = {
                        client_id: due
                        for client_id, due in next_poll.items()
                        if client_id in present_ids
                    }
                    for client_id in sorted(client_ids):
                        if stop_event.is_set() or not self.state_store.is_unlocked:
                            return
                        credentials = self.state_store.client_credentials(client_id)
                        if credentials is None:
                            next_poll.pop(client_id, None)
                            continue
                        settings = self.state_store.client_settings(client_id)
                        interval_seconds = settings["refreshIntervalSeconds"]
                        scheduled = next_poll.get(client_id)
                        due = (
                            now
                            if scheduled is None
                            or scheduled[1] != interval_seconds
                            else scheduled[0]
                        )
                        if now < due:
                            next_poll[client_id] = (due, interval_seconds)
                            continue
                        self._poll_client(
                            client_id,
                            discovered[client_id],
                            credentials,
                        )
                        next_poll[client_id] = (
                            time.monotonic()
                            + interval_seconds,
                            interval_seconds,
                        )
                except (OSError, RuntimeError, ValueError):
                    if self.state_store.is_unlocked:
                        LOG.exception("Status poller could not persist or process data")
            if stop_event.wait(1.0):
                return
