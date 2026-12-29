import ssl
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from app import create_app
from credential_store import InvalidPassphrase


CLIENT_ID = "homenodes-ir-relay-env-01"
SECOND_CLIENT_ID = "homenodes-water-heater-01"
MASTER_PASSPHRASE = "correct horse battery staple"
API_PASSWORD = "esp32-shared-api-password"
CERTIFICATE_PEM = (
    b"-----BEGIN CERTIFICATE-----\n"
    b"ZmFrZQ==\n"
    b"-----END CERTIFICATE-----\n"
)
STATUS_RESPONSE = {
    "client": {"clientId": CLIENT_ID, "status": "active"},
    "sensors": [
        {
            "id": "pir-presence",
            "name": "PIR-Bewegungsmelder",
            "type": "PIR",
            "status": "off",
            "values": [
                {
                    "name": "Bewegung erkannt",
                    "type": "bool",
                    "value": "false",
                }
            ],
        },
        {
            "id": "ir-relay-env-climate",
            "name": "Temperatur und Luftfeuchtigkeit",
            "type": "DHT20",
            "status": "on",
            "values": [
                {
                    "name": "Luftfeuchtigkeit",
                    "type": "float",
                    "value": "63.88006",
                },
                {
                    "name": "Temperatur (°C)",
                    "type": "float",
                    "value": "21.90208",
                },
            ],
        },
    ],
}


class FakeDiscovery:
    def __init__(self):
        self.clients = {
            CLIENT_ID: {
                "id": CLIENT_ID,
                "hostname": f"{CLIENT_ID}.local",
                "port": 443,
                "addresses": ["192.168.1.12"],
            }
        }

    def snapshot(self):
        return dict(self.clients)


class ClientDashboardTests(unittest.TestCase):
    def setUp(self):
        self.temporary_directory = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary_directory.name)
        self.certificate_directory = self.root / "clients"
        self.state_file = self.root / "data" / "controller-state.enc"
        self.status_requests = []
        self.schedule_requests = []
        self.actuator_setting_requests = []
        self.app = self.make_app()
        self.client = self.app.test_client()

    def tearDown(self):
        for app in [self.app]:
            app.extensions["status_service"].stop()
            app.extensions["credential_store"].lock()
        self.temporary_directory.cleanup()

    def make_app(self):
        return create_app(
            discovery=FakeDiscovery(),
            certificate_directory=self.certificate_directory,
            state_file=self.state_file,
            status_reader=self.read_status,
            schedule_writer=self.write_schedule,
            actuator_setting_writer=self.write_actuator_setting,
        )

    def read_status(
        self,
        client_id,
        hostname,
        port,
        addresses,
        certificate_path,
        api_user,
        api_password,
    ):
        self.status_requests.append(
            (
                client_id,
                hostname,
                port,
                addresses,
                certificate_path,
                api_user,
                api_password,
            )
        )
        return STATUS_RESPONSE

    def write_schedule(
        self,
        client_id,
        hostname,
        port,
        addresses,
        certificate_path,
        api_user,
        api_password,
        schedule_rules,
    ):
        self.schedule_requests.append(
            (
                client_id,
                hostname,
                port,
                addresses,
                certificate_path,
                api_user,
                api_password,
                schedule_rules,
            )
        )
        store = self.app.extensions["credential_store"]
        current = store.statuses()[client_id]["data"]
        updated = dict(current)
        updated_actuators = []
        for actuator in current["actuators"]:
            updated_actuator = dict(actuator)
            if actuator["id"] == "ir-relay-env-light-relay":
                updated_actuator["settings"] = [
                    {
                        **setting,
                        **(
                            {"value": schedule_rules}
                            if setting["id"] == "scheduleRules"
                            else {}
                        ),
                    }
                    for setting in actuator["settings"]
                ]
            updated_actuators.append(updated_actuator)
        updated["actuators"] = updated_actuators
        return updated

    def write_actuator_setting(
        self,
        client_id,
        hostname,
        port,
        addresses,
        certificate_path,
        api_user,
        api_password,
        setting_id,
        value,
    ):
        self.actuator_setting_requests.append(
            (
                client_id,
                hostname,
                port,
                addresses,
                certificate_path,
                api_user,
                api_password,
                setting_id,
                value,
            )
        )
        store = self.app.extensions["credential_store"]
        current = store.statuses()[client_id]["data"]
        updated = dict(current)
        updated_actuators = []
        for actuator in current["actuators"]:
            updated_actuator = dict(actuator)
            if actuator["id"] == "ir-relay-env-light-relay":
                updated_actuator["settings"] = [
                    {
                        **setting,
                        **({"value": value} if setting["id"] == setting_id else {}),
                    }
                    for setting in actuator["settings"]
                ]
            updated_actuators.append(updated_actuator)
        updated["actuators"] = updated_actuators
        return updated

    def post_json(self, path, payload, origin="https://localhost"):
        return self.client.post(
            path,
            json=payload,
            headers={"Origin": origin},
            base_url="https://localhost",
        )

    def initialize(self):
        return self.post_json(
            "/api/v1/security/unlock",
            {
                "setupToken": self.app.extensions["setup_token"],
                "masterPassphrase": MASTER_PASSPHRASE,
                "confirmMasterPassphrase": MASTER_PASSPHRASE,
            },
        )

    def test_dashboard_and_security_status_are_available_while_locked(self):
        dashboard = self.client.get("/", base_url="https://localhost")
        security = self.client.get(
            "/api/v1/security", base_url="https://localhost"
        )

        self.assertEqual(dashboard.status_code, 200)
        self.assertIn(b'id="security-panel"', dashboard.data)
        self.assertIn(b'id="value-settings-dialog"', dashboard.data)
        self.assertIn(b'id="certificate-settings-form"', dashboard.data)
        self.assertNotIn(b'id="value-settings-button"', dashboard.data)
        self.assertEqual(security.status_code, 200)
        self.assertEqual(
            security.get_json(),
            {
                "initialized": False,
                "unlocked": False,
                "serviceActive": False,
                "minimumPassphraseLength": 16,
                "discoveryError": None,
            },
        )

    def test_initialization_encrypts_secrets_and_starts_status_service(self):
        response = self.initialize()
        time.sleep(0.05)
        encrypted_data = self.state_file.read_bytes()

        self.assertEqual(response.status_code, 200)
        self.assertTrue(self.app.extensions["status_service"].is_running)
        self.assertNotIn(MASTER_PASSPHRASE.encode(), encrypted_data)
        self.assertNotIn(API_PASSWORD.encode(), encrypted_data)
        self.assertEqual(self.state_file.stat().st_mode & 0o777, 0o600)

    def test_wrong_passphrase_does_not_start_status_service(self):
        self.assertEqual(self.initialize().status_code, 200)
        self.post_json("/api/v1/security/lock", {})
        response = self.post_json(
            "/api/v1/security/unlock",
            {"masterPassphrase": "this is the wrong passphrase"},
        )

        self.assertEqual(response.status_code, 401)
        self.assertFalse(self.app.extensions["credential_store"].is_unlocked)
        self.assertFalse(self.app.extensions["status_service"].is_running)

    def test_repeated_wrong_passphrases_are_temporarily_rate_limited(self):
        self.assertEqual(self.initialize().status_code, 200)
        self.post_json("/api/v1/security/lock", {})
        store = self.app.extensions["credential_store"]
        with patch.object(
            store,
            "unlock",
            side_effect=InvalidPassphrase("wrong"),
        ):
            responses = [
                self.post_json(
                    "/api/v1/security/unlock",
                    {"masterPassphrase": "wrong passphrase"},
                )
                for _ in range(5)
            ]
            rate_limited = self.post_json(
                "/api/v1/security/unlock",
                {"masterPassphrase": "another wrong passphrase"},
            )

        self.assertTrue(all(response.status_code == 401 for response in responses))
        self.assertEqual(rate_limited.status_code, 429)
        self.assertEqual(rate_limited.headers["Retry-After"], "30")

    def test_restart_requires_unlock_again(self):
        self.assertEqual(self.initialize().status_code, 200)
        self.app.extensions["status_service"].stop()
        self.app.extensions["credential_store"].lock()
        restarted_app = self.make_app()

        response = restarted_app.test_client().get(
            "/api/v1/security", base_url="https://localhost"
        )

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.get_json()["initialized"])
        self.assertFalse(response.get_json()["unlocked"])
        self.assertFalse(response.get_json()["serviceActive"])
        restarted_app.extensions["status_service"].stop()
        restarted_app.extensions["credential_store"].lock()

    def test_saved_visibility_is_applied_after_restart_and_unlock(self):
        self.assertEqual(self.initialize().status_code, 200)
        store = self.app.extensions["credential_store"]
        response = self.post_json(
            "/api/v1/value-settings",
            {
                "clientId": CLIENT_ID,
                "sensorId": "ir-relay-env-climate",
                "sensorName": "Temperatur und Luftfeuchtigkeit",
                "valueName": "Temperatur (°C)",
                "valueType": "float",
                "visibility": "off",
                "maxEntries": 100,
                "widthPercent": 50,
            },
        )
        self.assertEqual(response.status_code, 200)
        store.record_status(
            CLIENT_ID,
            STATUS_RESPONSE,
            None,
            "2026-12-28T19:00:00+00:00",
        )

        self.app.extensions["status_service"].stop()
        store.lock()
        restarted_app = self.make_app()
        self.app = restarted_app
        self.client = restarted_app.test_client()
        unlock = self.post_json(
            "/api/v1/security/unlock",
            {"masterPassphrase": MASTER_PASSPHRASE},
        )
        self.assertEqual(unlock.status_code, 200)

        detail = self.client.get(
            f"/api/v1/clients/{CLIENT_ID}",
            base_url="https://localhost",
        ).get_json()["client"]
        temperature = next(
            value
            for value in detail["sensorValues"]
            if value["valueName"] == "Temperatur (°C)"
        )
        self.assertEqual(temperature["visibility"], "off")

    def test_status_polling_requires_uploaded_certificate_and_encrypts_response(self):
        self.assertEqual(self.initialize().status_code, 200)
        self.certificate_directory.mkdir(parents=True)
        (self.certificate_directory / f"{CLIENT_ID}.pem").write_bytes(
            CERTIFICATE_PEM
        )
        self.post_json(
            f"/api/v1/clients/{CLIENT_ID}/settings",
            {
                "apiUser": "KitchenClient",
                "apiPassword": API_PASSWORD,
                "refreshIntervalSeconds": 90,
            },
        )

        self.app.extensions["status_service"].poll_once()

        response = self.client.get(
            "/api/v1/clients", base_url="https://localhost"
        )
        status = response.get_json()["clients"][0]["status"]
        encrypted_data = self.state_file.read_bytes()

        self.assertEqual(
            self.status_requests[0][0:4],
            (CLIENT_ID, f"{CLIENT_ID}.local", 443, ["192.168.1.12"]),
        )
        self.assertEqual(
            self.status_requests[0][5:],
            ("KitchenClient", API_PASSWORD),
        )
        self.assertEqual(status["data"], STATUS_RESPONSE)
        self.assertIsNotNone(status["lastSuccessAt"])
        self.assertNotIn(API_PASSWORD.encode(), encrypted_data)
        self.assertNotIn(b'"temperatureC":21.5', encrypted_data)

    def test_poller_uses_independent_credentials_for_each_client(self):
        self.assertEqual(self.initialize().status_code, 200)
        discovery = self.app.extensions["mdns_discovery"]
        discovery.clients[SECOND_CLIENT_ID] = {
            "id": SECOND_CLIENT_ID,
            "hostname": f"{SECOND_CLIENT_ID}.local",
            "port": 443,
            "addresses": ["192.168.1.13"],
        }
        self.certificate_directory.mkdir(parents=True)
        for client_id in (CLIENT_ID, SECOND_CLIENT_ID):
            (self.certificate_directory / f"{client_id}.pem").write_bytes(
                CERTIFICATE_PEM
            )
        self.post_json(
            f"/api/v1/clients/{CLIENT_ID}/settings",
            {
                "apiUser": "KitchenUser",
                "apiPassword": "kitchen-password",
                "refreshIntervalSeconds": 15,
            },
        )
        self.post_json(
            f"/api/v1/clients/{SECOND_CLIENT_ID}/settings",
            {
                "apiUser": "BoilerUser",
                "apiPassword": "boiler-password",
                "refreshIntervalSeconds": 120,
            },
        )

        self.app.extensions["status_service"].poll_once()

        credentials_by_client = {
            request[0]: request[5:]
            for request in self.status_requests
        }
        self.assertEqual(
            credentials_by_client[CLIENT_ID],
            ("KitchenUser", "kitchen-password"),
        )
        self.assertEqual(
            credentials_by_client[SECOND_CLIENT_ID],
            ("BoilerUser", "boiler-password"),
        )

    def test_status_data_is_not_returned_to_locked_sessions(self):
        self.assertEqual(self.initialize().status_code, 200)
        self.app.extensions["status_service"].stop()
        self.app.extensions["credential_store"].lock()
        anonymous_client = self.app.test_client()

        response = anonymous_client.get(
            "/api/v1/clients", base_url="https://localhost"
        )

        self.assertIsNone(response.get_json()["clients"][0]["status"])
        self.assertFalse(response.get_json()["unlocked"])

    def test_updates_client_credentials_and_interval_without_returning_secrets(self):
        self.assertEqual(self.initialize().status_code, 200)

        response = self.post_json(
            f"/api/v1/clients/{CLIENT_ID}/settings",
            {
                "apiUser": "KitchenClient",
                "apiPassword": "new-client-password",
                "refreshIntervalSeconds": 3600,
            },
        )
        store = self.app.extensions["credential_store"]
        credentials = store.client_credentials(CLIENT_ID)
        settings = store.client_settings(CLIENT_ID)

        self.assertEqual(response.status_code, 200)
        self.assertNotIn("apiPassword", response.get_json())
        self.assertEqual(credentials, ("KitchenClient", "new-client-password"))
        self.assertEqual(settings["refreshIntervalSeconds"], 3600)
        self.assertTrue(settings["credentialConfigured"])

    def test_interval_can_be_saved_without_changing_client_credentials(self):
        self.assertEqual(self.initialize().status_code, 200)
        store = self.app.extensions["credential_store"]
        interval_only = self.post_json(
            f"/api/v1/clients/{CLIENT_ID}/settings",
            {
                "apiUser": "",
                "apiPassword": "",
                "refreshIntervalSeconds": 90,
            },
        )
        self.assertEqual(interval_only.status_code, 200)
        self.assertIsNone(store.client_credentials(CLIENT_ID))
        self.assertEqual(
            store.client_settings(CLIENT_ID)["refreshIntervalSeconds"],
            90,
        )
        self.post_json(
            f"/api/v1/clients/{CLIENT_ID}/settings",
            {
                "apiUser": "KitchenClient",
                "apiPassword": "existing-password",
                "refreshIntervalSeconds": 60,
            },
        )

        response = self.post_json(
            f"/api/v1/clients/{CLIENT_ID}/settings",
            {
                "apiUser": "",
                "apiPassword": "",
                "refreshIntervalSeconds": 180,
            },
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            store.client_credentials(CLIENT_ID),
            ("KitchenClient", "existing-password"),
        )
        self.assertEqual(
            store.client_settings(CLIENT_ID)["refreshIntervalSeconds"],
            180,
        )

    def test_rejects_out_of_range_client_refresh_interval(self):
        self.assertEqual(self.initialize().status_code, 200)

        response = self.post_json(
            f"/api/v1/clients/{CLIENT_ID}/settings",
            {
                "apiUser": "KitchenClient",
                "apiPassword": "new-client-password",
                "refreshIntervalSeconds": 14,
            },
        )

        self.assertEqual(response.status_code, 400)

    def test_client_detail_returns_settings_metadata_but_never_credentials(self):
        self.assertEqual(self.initialize().status_code, 200)
        self.post_json(
            f"/api/v1/clients/{CLIENT_ID}/settings",
            {
                "apiUser": "KitchenClient",
                "apiPassword": "new-client-password",
                "refreshIntervalSeconds": 120,
            },
        )

        response = self.client.get(
            f"/api/v1/clients/{CLIENT_ID}",
            base_url="https://localhost",
        )
        result = response.get_json()["client"]

        self.assertEqual(response.status_code, 200)
        self.assertTrue(result["credentialConfigured"])
        self.assertEqual(result["refreshIntervalSeconds"], 120)
        self.assertNotIn("apiUser", result)
        self.assertNotIn("apiPassword", result)
        self.assertNotIn(b"new-client-password", response.data)

    def test_value_settings_and_graph_history_are_exposed_per_sensor_value(self):
        self.assertEqual(self.initialize().status_code, 200)
        store = self.app.extensions["credential_store"]
        store.record_status(
            CLIENT_ID,
            STATUS_RESPONSE,
            None,
            "2026-12-28T19:00:00+00:00",
        )
        catalog = self.client.get(
            "/api/v1/value-settings",
            base_url="https://localhost",
        ).get_json()["values"]
        initial = next(
            value
            for value in catalog
            if value["valueName"] == "Temperatur (°C)"
        )
        self.assertEqual(initial["visibility"], "on")
        self.assertEqual(initial["widthPercent"], 50)

        payload = {
            "clientId": CLIENT_ID,
            "sensorId": "ir-relay-env-climate",
            "sensorName": "Temperatur und Luftfeuchtigkeit",
            "valueName": "Temperatur (°C)",
            "valueType": "float",
            "visibility": "graph",
            "maxEntries": 10,
            "widthPercent": 25,
        }
        response = self.post_json("/api/v1/value-settings", payload)
        self.assertEqual(response.status_code, 200)

        for sample in range(12):
            data = {
                **STATUS_RESPONSE,
                "sensors": [
                    {
                        **sensor,
                        "values": [
                            {
                                **value,
                                "value": str(sample),
                            }
                            if value["name"] == "Temperatur (°C)"
                            else value
                            for value in sensor["values"]
                        ],
                    }
                    for sensor in STATUS_RESPONSE["sensors"]
                ],
            }
            store.record_status(
                CLIENT_ID,
                data,
                None,
                f"2026-12-28T19:{sample:02}:00+00:00",
            )

        detail = self.client.get(
            f"/api/v1/clients/{CLIENT_ID}",
            base_url="https://localhost",
        ).get_json()["client"]
        temperature = next(
            value
            for value in detail["sensorValues"]
            if value["valueName"] == "Temperatur (°C)"
        )
        self.assertEqual(temperature["value"], "11")
        self.assertEqual(temperature["visibility"], "graph")
        self.assertEqual(temperature["widthPercent"], 25)
        self.assertEqual(len(temperature["history"]), 10)
        self.assertEqual(temperature["history"][0]["value"], "2")

        missing_data = {
            **STATUS_RESPONSE,
            "sensors": [
                {
                    **sensor,
                    "values": [
                        value
                        for value in sensor["values"]
                        if value["name"] != "Temperatur (°C)"
                    ],
                }
                for sensor in STATUS_RESPONSE["sensors"]
            ],
        }
        store.record_status(
            CLIENT_ID,
            missing_data,
            None,
            "2026-12-28T19:31:00+00:00",
        )
        missing_detail = self.client.get(
            f"/api/v1/clients/{CLIENT_ID}",
            base_url="https://localhost",
        ).get_json()["client"]
        missing_temperature = next(
            value
            for value in missing_detail["sensorValues"]
            if value["valueName"] == "Temperatur (°C)"
        )
        self.assertTrue(missing_temperature["missing"])
        self.assertEqual(len(missing_temperature["history"]), 10)

        payload["visibility"] = "delete"
        deleted = self.post_json("/api/v1/value-settings", payload)
        self.assertEqual(deleted.status_code, 200)
        self.assertEqual(deleted.get_json()["visibility"], "off")
        self.assertEqual(
            store.value_history(
                CLIENT_ID,
                "ir-relay-env-climate",
                "Temperatur (°C)",
            ),
            [],
        )
        payload["visibility"] = "table"
        table_mode = self.post_json("/api/v1/value-settings", payload)
        self.assertEqual(table_mode.status_code, 200)
        store.record_status(
            CLIENT_ID,
            STATUS_RESPONSE,
            None,
            "2026-12-28T19:32:00+00:00",
        )
        table_detail = self.client.get(
            f"/api/v1/clients/{CLIENT_ID}",
            base_url="https://localhost",
        ).get_json()["client"]
        table_temperature = next(
            value
            for value in table_detail["sensorValues"]
            if value["valueName"] == "Temperatur (°C)"
        )
        self.assertEqual(table_temperature["visibility"], "table")
        self.assertEqual(len(table_temperature["history"]), 1)

    def test_actuator_values_and_visibility_are_exposed_per_client(self):
        self.assertEqual(self.initialize().status_code, 200)
        store = self.app.extensions["credential_store"]
        actuator_response = {
            **STATUS_RESPONSE,
            "actuators": [
                {
                    "id": "ir-relay-env-light-relay",
                    "name": "Lichtrelais",
                    "type": "relay",
                    "state": {"type": "bool", "value": True},
                    "settings": [
                        {
                            "id": "mode",
                            "name": "Betriebsmodus",
                            "type": "enum",
                            "value": "auto",
                            "options": ["on", "off", "auto"],
                        },
                        {
                            "id": "scheduleRules",
                            "name": "Zeitregeln",
                            "type": "schedule",
                            "value": [
                                {
                                    "startTime": "18:00",
                                    "endTime": "22:00",
                                    "operatingMode": "off",
                                },
                                {
                                    "startTime": "19:00",
                                    "endTime": "19:30",
                                    "operatingMode": "auto",
                                    "runOnDurationMinutes": 2,
                                },
                            ],
                        },
                    ],
                }
            ],
        }
        store.record_status(
            CLIENT_ID,
            actuator_response,
            None,
            "2026-12-29T11:00:00+00:00",
        )

        detail = self.client.get(
            f"/api/v1/clients/{CLIENT_ID}",
            base_url="https://localhost",
        ).get_json()["client"]
        rules = next(
            value
            for value in detail["actuatorValues"]
            if value["fieldId"] == "scheduleRules"
        )
        self.assertEqual(rules["visibility"], "visible")
        self.assertEqual(rules["value"][1]["operatingMode"], "auto")
        settings_catalog = self.client.get(
            "/api/v1/value-settings",
            base_url="https://localhost",
        ).get_json()["actuators"]
        self.assertIn(
            "scheduleRules",
            [value["fieldId"] for value in settings_catalog],
        )

        response = self.post_json(
            "/api/v1/actuator-visibility",
            {
                "clientId": CLIENT_ID,
                "actuatorId": "ir-relay-env-light-relay",
                "fieldId": "scheduleRules",
                "visibility": "settingsOnly",
            },
        )
        self.assertEqual(response.status_code, 200)
        updated = self.client.get(
            f"/api/v1/clients/{CLIENT_ID}",
            base_url="https://localhost",
        ).get_json()["client"]
        updated_rules = next(
            value
            for value in updated["actuatorValues"]
            if value["fieldId"] == "scheduleRules"
        )
        self.assertEqual(updated_rules["visibility"], "settingsOnly")

    def test_schedule_rules_can_be_updated_through_the_clients_settings(self):
        self.assertEqual(self.initialize().status_code, 200)
        self.certificate_directory.mkdir(parents=True)
        certificate_path = self.certificate_directory / f"{CLIENT_ID}.pem"
        certificate_path.write_bytes(CERTIFICATE_PEM)
        self.post_json(
            f"/api/v1/clients/{CLIENT_ID}/settings",
            {
                "apiUser": "KitchenClient",
                "apiPassword": API_PASSWORD,
                "refreshIntervalSeconds": 90,
            },
        )
        initial_status = {
            **STATUS_RESPONSE,
            "actuators": [
                {
                    "id": "ir-relay-env-light-relay",
                    "name": "Lichtrelais",
                    "type": "relay",
                    "state": {"type": "bool", "value": False},
                    "settings": [
                        {
                            "id": "defaultRunOnDurationMinutes",
                            "name": "Standard-Nachlaufzeit",
                            "type": "integer",
                            "value": 4,
                        },
                        {
                            "id": "scheduleRules",
                            "name": "Zeitregeln",
                            "type": "schedule",
                            "value": [],
                        },
                    ],
                }
            ],
        }
        self.app.extensions["credential_store"].record_status(
            CLIENT_ID,
            initial_status,
            None,
            "2026-12-29T11:00:00+00:00",
        )
        schedule_rules = [
            {
                "startTime": "18:00",
                "endTime": "22:00",
                "operatingMode": "off",
            },
            {
                "startTime": "19:00",
                "endTime": "19:30",
                "operatingMode": "auto",
                "runOnDurationMinutes": 2,
            },
        ]

        response = self.post_json(
            f"/api/v1/clients/{CLIENT_ID}/actuators/"
            "ir-relay-env-light-relay/schedule-rules",
            {"scheduleRules": schedule_rules},
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            self.schedule_requests[0],
            (
                CLIENT_ID,
                f"{CLIENT_ID}.local",
                443,
                ["192.168.1.12"],
                str(certificate_path),
                "KitchenClient",
                API_PASSWORD,
                schedule_rules,
            ),
        )
        stored_status = self.app.extensions["credential_store"].statuses()[
            CLIENT_ID
        ]["data"]
        settings = stored_status["actuators"][0]["settings"]
        self.assertEqual(settings[0]["value"], 4)
        self.assertEqual(settings[1]["value"], schedule_rules)
        self.assertEqual(
            self.app.extensions["credential_store"].value_history(
                CLIENT_ID,
                "ir-relay-env-climate",
                "Luftfeuchtigkeit",
            ),
            [],
        )

    def test_actuator_mode_and_default_run_on_duration_can_be_updated(self):
        self.assertEqual(self.initialize().status_code, 200)
        self.certificate_directory.mkdir(parents=True)
        certificate_path = self.certificate_directory / f"{CLIENT_ID}.pem"
        certificate_path.write_bytes(CERTIFICATE_PEM)
        self.post_json(
            f"/api/v1/clients/{CLIENT_ID}/settings",
            {
                "apiUser": "KitchenClient",
                "apiPassword": API_PASSWORD,
                "refreshIntervalSeconds": 90,
            },
        )
        initial_status = {
            **STATUS_RESPONSE,
            "actuators": [
                {
                    "id": "ir-relay-env-light-relay",
                    "name": "Lichtrelais",
                    "settings": [
                        {
                            "id": "mode",
                            "name": "Betriebsmodus",
                            "type": "enum",
                            "value": "auto",
                            "options": ["on", "off", "auto"],
                        },
                        {
                            "id": "defaultRunOnDurationMinutes",
                            "name": "Standard-Nachlaufzeit",
                            "type": "integer",
                            "value": 4,
                            "min": 0,
                            "max": 1440,
                            "unit": "min",
                        },
                    ],
                }
            ],
        }
        self.app.extensions["credential_store"].record_status(
            CLIENT_ID,
            initial_status,
            None,
            "2026-12-29T11:00:00+00:00",
        )

        mode_response = self.post_json(
            f"/api/v1/clients/{CLIENT_ID}/actuators/"
            "ir-relay-env-light-relay/settings/mode",
            {"value": "off"},
        )
        duration_response = self.post_json(
            f"/api/v1/clients/{CLIENT_ID}/actuators/"
            "ir-relay-env-light-relay/settings/defaultRunOnDurationMinutes",
            {"value": 12},
        )

        self.assertEqual(mode_response.status_code, 200)
        self.assertEqual(duration_response.status_code, 200)
        self.assertEqual(
            self.actuator_setting_requests,
            [
                (
                    CLIENT_ID,
                    f"{CLIENT_ID}.local",
                    443,
                    ["192.168.1.12"],
                    str(certificate_path),
                    "KitchenClient",
                    API_PASSWORD,
                    "mode",
                    "off",
                ),
                (
                    CLIENT_ID,
                    f"{CLIENT_ID}.local",
                    443,
                    ["192.168.1.12"],
                    str(certificate_path),
                    "KitchenClient",
                    API_PASSWORD,
                    "defaultRunOnDurationMinutes",
                    12,
                ),
            ],
        )
        stored_settings = self.app.extensions["credential_store"].statuses()[
            CLIENT_ID
        ]["data"]["actuators"][0]["settings"]
        self.assertEqual(stored_settings[0]["value"], "off")
        self.assertEqual(stored_settings[1]["value"], 12)

    def test_actuator_setting_updates_reject_invalid_values_without_device_write(self):
        self.assertEqual(self.initialize().status_code, 200)
        self.app.extensions["credential_store"].record_status(
            CLIENT_ID,
            {
                **STATUS_RESPONSE,
                "actuators": [
                    {
                        "id": "ir-relay-env-light-relay",
                        "settings": [
                            {
                                "id": "mode",
                                "type": "enum",
                                "value": "auto",
                                "options": ["on", "off", "auto"],
                            },
                            {
                                "id": "defaultRunOnDurationMinutes",
                                "type": "integer",
                                "value": 4,
                                "min": 0,
                                "max": 1440,
                            },
                        ],
                    }
                ],
            },
            None,
            "2026-12-29T11:00:00+00:00",
        )

        invalid_mode = self.post_json(
            f"/api/v1/clients/{CLIENT_ID}/actuators/"
            "ir-relay-env-light-relay/settings/mode",
            {"value": "standby"},
        )
        invalid_duration = self.post_json(
            f"/api/v1/clients/{CLIENT_ID}/actuators/"
            "ir-relay-env-light-relay/settings/defaultRunOnDurationMinutes",
            {"value": 1441},
        )

        self.assertEqual(invalid_mode.status_code, 400)
        self.assertEqual(invalid_duration.status_code, 400)
        self.assertEqual(self.actuator_setting_requests, [])

    def test_schedule_rule_updates_reject_invalid_rules_without_calling_client(self):
        self.assertEqual(self.initialize().status_code, 200)
        self.certificate_directory.mkdir(parents=True)
        (self.certificate_directory / f"{CLIENT_ID}.pem").write_bytes(
            CERTIFICATE_PEM
        )
        self.post_json(
            f"/api/v1/clients/{CLIENT_ID}/settings",
            {
                "apiUser": "KitchenClient",
                "apiPassword": API_PASSWORD,
                "refreshIntervalSeconds": 90,
            },
        )
        self.app.extensions["credential_store"].record_status(
            CLIENT_ID,
            {
                **STATUS_RESPONSE,
                "actuators": [
                    {
                        "id": "ir-relay-env-light-relay",
                        "settings": [
                            {
                                "id": "scheduleRules",
                                "type": "schedule",
                                "value": [],
                            }
                        ],
                    }
                ],
            },
            None,
            "2026-12-29T11:00:00+00:00",
        )

        response = self.post_json(
            f"/api/v1/clients/{CLIENT_ID}/actuators/"
            "ir-relay-env-light-relay/schedule-rules",
            {
                "scheduleRules": [
                    {
                        "startTime": "19:00",
                        "endTime": "20:00",
                        "operatingMode": "off",
                        "runOnDurationMinutes": 5,
                    }
                ]
            },
        )

        self.assertEqual(response.status_code, 400)
        self.assertEqual(self.schedule_requests, [])

    def test_lock_stops_polling_and_invalidates_session(self):
        self.assertEqual(self.initialize().status_code, 200)

        response = self.post_json("/api/v1/security/lock", {})
        clients_response = self.client.get(
            "/api/v1/clients", base_url="https://localhost"
        )

        self.assertEqual(response.status_code, 200)
        self.assertFalse(self.app.extensions["status_service"].is_running)
        self.assertFalse(clients_response.get_json()["unlocked"])
        self.assertIsNone(clients_response.get_json()["clients"][0]["status"])

    def test_mutations_require_same_origin_https_and_unlocked_session(self):
        locked_upload = self.client.post(
            f"/api/v1/clients/{CLIENT_ID}/certificate",
            data={"certificate": (BytesFile(CERTIFICATE_PEM), "client.pem")},
            headers={"Origin": "https://localhost"},
            content_type="multipart/form-data",
            base_url="https://localhost",
        )
        cross_origin_setup = self.post_json(
            "/api/v1/security/unlock",
            {
                "setupToken": self.app.extensions["setup_token"],
                "masterPassphrase": MASTER_PASSPHRASE,
                "confirmMasterPassphrase": MASTER_PASSPHRASE,
            },
            origin="https://attacker.example",
        )
        insecure_setup = self.client.post(
            "/api/v1/security/unlock",
            json={
                "setupToken": self.app.extensions["setup_token"],
                "masterPassphrase": MASTER_PASSPHRASE,
                "confirmMasterPassphrase": MASTER_PASSPHRASE,
            },
            headers={"Origin": "http://localhost"},
            base_url="https://localhost",
        )

        self.assertEqual(locked_upload.status_code, 423)
        self.assertEqual(cross_origin_setup.status_code, 403)
        self.assertEqual(insecure_setup.status_code, 403)
        self.assertFalse(self.state_file.exists())

    def test_first_initialization_requires_one_time_setup_token(self):
        response = self.post_json(
            "/api/v1/security/unlock",
            {
                "setupToken": "incorrect-token",
                "masterPassphrase": MASTER_PASSPHRASE,
                "confirmMasterPassphrase": MASTER_PASSPHRASE,
            },
        )

        self.assertEqual(response.status_code, 401)
        self.assertFalse(self.state_file.exists())

    @patch("app.ssl.SSLContext.load_verify_locations")
    def test_uploads_public_certificate_only_while_unlocked(
        self, load_verify_locations
    ):
        self.assertEqual(self.initialize().status_code, 200)
        response = self.client.post(
            f"/api/v1/clients/{CLIENT_ID}/certificate",
            data={"certificate": (BytesFile(CERTIFICATE_PEM), "client.pem")},
            headers={"Origin": "https://localhost"},
            content_type="multipart/form-data",
            base_url="https://localhost",
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            (self.certificate_directory / f"{CLIENT_ID}.pem").read_bytes(),
            CERTIFICATE_PEM,
        )
        load_verify_locations.assert_called_once()

    @patch("app.ssl.SSLContext.load_verify_locations")
    def test_rejects_private_keys_and_invalid_certificates(
        self, load_verify_locations
    ):
        self.assertEqual(self.initialize().status_code, 200)
        private_key = self.client.post(
            f"/api/v1/clients/{CLIENT_ID}/certificate",
            data={
                "certificate": (
                    BytesFile(
                        b"-----BEGIN PRIVATE KEY-----\nZmFrZQ==\n"
                        b"-----END PRIVATE KEY-----\n"
                    ),
                    "client.pem",
                )
            },
            headers={"Origin": "https://localhost"},
            content_type="multipart/form-data",
            base_url="https://localhost",
        )
        load_verify_locations.side_effect = ssl.SSLError("invalid certificate")
        invalid_certificate = self.client.post(
            f"/api/v1/clients/{CLIENT_ID}/certificate",
            data={"certificate": (BytesFile(CERTIFICATE_PEM), "client.pem")},
            headers={"Origin": "https://localhost"},
            content_type="multipart/form-data",
            base_url="https://localhost",
        )

        self.assertEqual(private_key.status_code, 400)
        self.assertEqual(invalid_certificate.status_code, 400)
        self.assertFalse(
            (self.certificate_directory / f"{CLIENT_ID}.pem").exists()
        )


class BytesFile:
    def __init__(self, content):
        self.content = content
        self.position = 0

    def read(self, size=-1):
        if size < 0:
            size = len(self.content) - self.position
        content = self.content[self.position : self.position + size]
        self.position += len(content)
        return content


if __name__ == "__main__":
    unittest.main()
