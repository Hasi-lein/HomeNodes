from __future__ import annotations

import logging
import re
import threading

from zeroconf import IPVersion, ServiceBrowser, ServiceListener, Zeroconf


LOG = logging.getLogger("homenodes.client_discovery")
HTTPS_SERVICE_TYPE = "_https._tcp.local."
CLIENT_ID_PATTERN = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\Z")


def client_id_from_hostname(hostname: str) -> str | None:
    normalized = hostname.rstrip(".").lower()
    if not normalized.endswith(".local"):
        return None
    client_id = normalized[: -len(".local")]
    if "." in client_id or not CLIENT_ID_PATTERN.fullmatch(client_id):
        return None
    return client_id


class MdnsClientDiscovery(ServiceListener):
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._services: dict[str, str] = {}
        self._clients: dict[str, dict[str, object]] = {}
        self._zeroconf: Zeroconf | None = None
        self._browser: ServiceBrowser | None = None

    def start(self) -> None:
        if self._zeroconf is not None:
            return
        self._zeroconf = Zeroconf(ip_version=IPVersion.V4Only)
        try:
            self._browser = ServiceBrowser(
                self._zeroconf, HTTPS_SERVICE_TYPE, self
            )
        except Exception:
            self._zeroconf.close()
            self._zeroconf = None
            raise
        LOG.info("Listening for %s clients using mDNS", HTTPS_SERVICE_TYPE)

    def close(self) -> None:
        browser = self._browser
        zeroconf = self._zeroconf
        self._browser = None
        self._zeroconf = None
        if browser is not None:
            browser.cancel()
        if zeroconf is not None:
            zeroconf.close()

    def add_service(self, zeroconf: Zeroconf, service_type: str, name: str) -> None:
        self._read_service(zeroconf, service_type, name)

    def update_service(
        self, zeroconf: Zeroconf, service_type: str, name: str
    ) -> None:
        self._read_service(zeroconf, service_type, name)

    def remove_service(
        self, zeroconf: Zeroconf, service_type: str, name: str
    ) -> None:
        del zeroconf, service_type
        with self._lock:
            client_id = self._services.pop(name, None)
            if client_id is not None and client_id not in self._services.values():
                self._clients.pop(client_id, None)
        if client_id is not None:
            LOG.info("mDNS client %s is no longer available", client_id)

    def snapshot(self) -> dict[str, dict[str, object]]:
        with self._lock:
            return {
                client_id: dict(client)
                for client_id, client in self._clients.items()
            }

    def _read_service(
        self, zeroconf: Zeroconf, service_type: str, name: str
    ) -> None:
        info = zeroconf.get_service_info(service_type, name, timeout=1000)
        if info is None or info.port < 1 or info.port > 65535:
            return
        hostname = info.server or ""
        client_id = client_id_from_hostname(hostname)
        if client_id is None:
            LOG.debug("Ignoring HTTPS service with non-HomeNodes host %r", hostname)
            return

        normalized_hostname = hostname.rstrip(".").lower()
        with self._lock:
            previous_id = self._services.get(name)
            if previous_id is not None and previous_id != client_id:
                self._clients.pop(previous_id, None)
            self._services[name] = client_id
            self._clients[client_id] = {
                "id": client_id,
                "hostname": normalized_hostname,
                "port": info.port,
            }
        LOG.info("Discovered HomeNodes client %s at %s", client_id, normalized_hostname)
