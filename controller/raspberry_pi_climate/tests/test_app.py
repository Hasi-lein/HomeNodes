import json
import tempfile
import threading
import time
import unittest
from datetime import datetime, timezone
from pathlib import Path

from app import JsonLinesStore, create_app, run_camera_sensor_loop


def make_record(sampled_at, temperature=21.25, humidity=48.5):
    return {
        "sampledAt": datetime.fromtimestamp(
            sampled_at, tz=timezone.utc
        ).isoformat(timespec="seconds"),
        "temperatureC": temperature,
        "humidityPercent": humidity,
    }


class FakeClimateApi:
    def __init__(self):
        self.target_temperature = 21.0
        self.requests = []

    def read_status(self):
        return {
            "client": {
                "clientId": "esp32-relay-01",
                "status": "active",
                "methods": [
                    {"method": "GET", "path": "/api/v1/status"},
                    {"method": "POST", "path": "/api/v1/relay"},
                ],
            },
            "sensors": [],
            "actuators": [],
        }

    def request(self, path, method, body):
        self.requests.append((path, method, body))
        return {"client": {"status": "active"}}

    def set_target_temperature(self, target_temperature_c):
        self.target_temperature = target_temperature_c
        return {
            "relayStatus": "off",
            "enabled": True,
            "controlReason": "automatic_control",
            "targetTemperatureC": target_temperature_c,
        }


class FakeCameraApi:
    def __init__(self, stop_event=None):
        self.stop_event = stop_event

    def read_status(self):
        if self.stop_event:
            self.stop_event.set()
        return {
            "sensors": [
                {
                    "id": "terrace-climate",
                    "type": "DHT20",
                    "status": "on",
                    "temperatureC": 12.4,
                    "relativeHumidityPercent": 74.48,
                }
            ]
        }


class FakeDiscovery:
    def __init__(self, clients):
        self.clients = clients

    def snapshot(self):
        return self.clients


class ClimateApiTests(unittest.TestCase):
    def setUp(self):
        self.temporary_directory = tempfile.TemporaryDirectory()
        self.file_path = str(
            Path(self.temporary_directory.name) / "readings.jsonl"
        )
        self.camera_file_path = str(
            Path(self.temporary_directory.name) / "camera-readings.jsonl"
        )
        self.store = JsonLinesStore(self.file_path)
        self.camera_store = JsonLinesStore(self.camera_file_path)
        self.app = create_app(
            self.file_path,
            "Test-Raum",
            self.store,
            self.camera_store,
        )
        self.client = self.app.test_client()

    def tearDown(self):
        self.temporary_directory.cleanup()

    def test_dashboard_starts_with_only_the_client_list(self):
        response = self.client.get("/")

        self.assertEqual(response.status_code, 200)
        self.assertIn(b'id="client-list"', response.data)
        self.assertNotIn(b'class="room-section"', response.data)
        self.assertNotIn(b'id="temperature"', response.data)

    def test_status_reports_waiting_when_no_sample_was_taken(self):
        response = self.client.get("/api/v1/status")

        self.assertEqual(response.status_code, 200)
        data = response.get_json()
        self.assertEqual(data["client"]["status"], "waiting")
        self.assertEqual(data["client"]["sensorName"], "Test-Raum")
        self.assertIsNone(data["reading"])

    def test_status_returns_latest_appended_reading(self):
        record = make_record(time.time())
        record["heater"] = {
            "relayStatus": "off",
            "enabled": True,
            "controlReason": "automatic_control",
            "targetTemperatureC": 21.0,
        }
        self.store.append(record)

        response = self.client.get("/api/v1/status")

        self.assertEqual(response.status_code, 200)
        data = response.get_json()
        self.assertEqual(data["reading"]["temperatureC"], 21.25)
        self.assertEqual(data["reading"]["humidityPercent"], 48.5)
        self.assertEqual(data["heater"]["relayStatus"], "off")
        self.assertEqual(data["heater"]["targetTemperatureC"], 21.0)

    def test_graph_returns_individual_saved_measurements(self):
        sampled_at = time.time() - 5
        self.store.append(make_record(sampled_at, 20.0, 45.0))
        self.store.append(make_record(sampled_at + 1, 21.0, 46.0))

        response = self.client.get("/api/v1/readings?hours=1")

        self.assertEqual(response.status_code, 200)
        points = response.get_json()["points"]
        self.assertEqual(len(points), 2)
        self.assertEqual(points[0]["temperatureC"], 20.0)
        self.assertEqual(points[1]["temperatureC"], 21.0)

    def test_graph_rejects_unsupported_range(self):
        response = self.client.get("/api/v1/readings?hours=2")

        self.assertEqual(response.status_code, 400)

    def test_graph_returns_camera_measurements_from_separate_archive(self):
        sampled_at = time.time() - 5
        self.camera_store.append(make_record(sampled_at, 12.4, 74.48))
        self.store.append(make_record(sampled_at, 21.2, 48.5))

        response = self.client.get(
            "/api/v1/readings?clientId=homenodes-terrace-cam-01&hours=1"
        )

        self.assertEqual(response.status_code, 200)
        points = response.get_json()["points"]
        self.assertEqual(len(points), 1)
        self.assertEqual(points[0]["temperatureC"], 12.4)
        self.assertEqual(points[0]["humidityPercent"], 74.48)

    def test_graph_rejects_unknown_client_id(self):
        response = self.client.get(
            "/api/v1/readings?clientId=unknown&hours=1"
        )

        self.assertEqual(response.status_code, 400)

    def test_camera_sampler_persists_fresh_measurement(self):
        stop_event = threading.Event()
        camera_api = FakeCameraApi(stop_event)

        run_camera_sensor_loop(
            camera_api,
            self.camera_store,
            interval_seconds=60,
            stop_event=stop_event,
        )

        reading = self.camera_store.latest()
        self.assertEqual(reading["temperatureC"], 12.4)
        self.assertEqual(reading["humidityPercent"], 74.48)
        self.assertIsNone(reading["batteryVoltageV"])

    def test_target_temperature_is_forwarded_to_esp_and_returned(self):
        climate_api = FakeClimateApi()
        self.app.extensions["climate_sensor"] = climate_api

        response = self.client.post(
            "/api/v1/heater/target",
            json={"targetTemperatureC": 22.5},
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(climate_api.target_temperature, 22.5)
        self.assertEqual(
            response.get_json()["heater"]["targetTemperatureC"], 22.5
        )

    def test_target_temperature_rejects_out_of_range_value(self):
        climate_api = FakeClimateApi()
        self.app.extensions["climate_sensor"] = climate_api

        response = self.client.post(
            "/api/v1/heater/target",
            json={"targetTemperatureC": 36},
        )

        self.assertEqual(response.status_code, 400)
        self.assertEqual(climate_api.target_temperature, 21.0)

    def test_target_temperature_rejects_unknown_fields(self):
        response = self.client.post(
            "/api/v1/heater/target",
            json={"targetTemperatureC": 22, "heaterEnabled": True},
        )

        self.assertEqual(response.status_code, 400)

    def test_clients_endpoint_returns_live_client_properties_and_methods(self):
        climate_api = FakeClimateApi()
        self.app.extensions["client_apis"]["esp32-relay-01"] = climate_api

        response = self.client.get("/api/v1/clients")

        self.assertEqual(response.status_code, 200)
        clients = response.get_json()["clients"]
        self.assertEqual(
            [client["id"] for client in clients],
            ["esp32-relay-01", "homenodes-terrace-cam-01"],
        )
        self.assertEqual(clients[0]["status"], "active")
        self.assertEqual(
            clients[0]["data"]["client"]["clientId"], "esp32-relay-01"
        )
        self.assertEqual(
            clients[0]["methods"][1]["path"], "/api/v1/relay"
        )
        self.assertEqual(clients[1]["status"], "error")

    def test_clients_endpoint_lists_discovered_unconfigured_devices(self):
        client_id = "homenodes-ir-relay-env-01"
        self.app.extensions["mdns_discovery"] = FakeDiscovery(
            {
                client_id: {
                    "id": client_id,
                    "hostname": f"{client_id}.local",
                    "port": 443,
                }
            }
        )
        self.app.extensions["client_metadata"][client_id] = {
            "name": "PIR Licht"
        }

        response = self.client.get("/api/v1/clients")

        self.assertEqual(response.status_code, 200)
        clients = response.get_json()["clients"]
        discovered = next(item for item in clients if item["id"] == client_id)
        self.assertEqual(discovered["name"], "PIR Licht")
        self.assertEqual(discovered["status"], "discovered")
        self.assertIsNone(discovered["data"])
        self.assertIn("Serverzertifikat", discovered["lastError"])

    def test_unconfigured_discovered_client_cannot_receive_commands(self):
        client_id = "homenodes-ir-relay-env-01"
        self.app.extensions["mdns_discovery"] = FakeDiscovery(
            {client_id: {"id": client_id, "hostname": f"{client_id}.local"}}
        )

        response = self.client.post(
            f"/api/v1/clients/{client_id}/method",
            json={
                "method": "POST",
                "path": "/api/v1/light",
                "body": {"mode": "off"},
            },
        )

        self.assertEqual(response.status_code, 503)

    def test_discovered_method_validation_rejects_unsafe_requests(self):
        client_id = "homenodes-ir-relay-env-01"
        self.app.extensions["mdns_discovery"] = FakeDiscovery(
            {client_id: {"id": client_id, "hostname": f"{client_id}.local"}}
        )
        device_api = FakeClimateApi()
        self.app.extensions["client_apis"][client_id] = device_api
        valid = self.client.post(
            f"/api/v1/clients/{client_id}/method",
            json={
                "method": "POST",
                "path": "/api/v1/light",
                "body": {"mode": "timed", "durationMinutes": 5},
            },
        )
        invalid = self.client.post(
            f"/api/v1/clients/{client_id}/method",
            json={
                "method": "POST",
                "path": "https://example.invalid/",
                "body": {"mode": "off"},
            },
        )

        self.assertEqual(valid.status_code, 200)
        self.assertEqual(invalid.status_code, 400)
        self.assertEqual(
            device_api.requests,
            [("/api/v1/light", "POST", {"mode": "timed", "durationMinutes": 5})],
        )

    def test_client_method_forwards_validated_relay_command(self):
        climate_api = FakeClimateApi()
        self.app.extensions["client_apis"]["esp32-relay-01"] = climate_api

        response = self.client.post(
            "/api/v1/clients/esp32-relay-01/method",
            json={
                "method": "POST",
                "path": "/api/v1/relay",
                "body": {"state": "off"},
            },
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            climate_api.requests,
            [("/api/v1/relay", "POST", {"state": "off"})],
        )

    def test_client_method_rejects_unknown_paths_and_invalid_values(self):
        climate_api = FakeClimateApi()
        self.app.extensions["client_apis"]["esp32-relay-01"] = climate_api
        requests = (
            {
                "method": "POST",
                "path": "https://example.invalid/",
                "body": {"state": "off"},
            },
            {
                "method": "POST",
                "path": "/api/v1/relay",
                "body": {"state": ["off"]},
            },
            {
                "method": "GET",
                "path": "/api/v1/status",
            },
        )

        for payload in requests:
            with self.subTest(payload=payload):
                response = self.client.post(
                    "/api/v1/clients/esp32-relay-01/method", json=payload
                )
                self.assertEqual(response.status_code, 400)
        self.assertEqual(climate_api.requests, [])

    def test_store_compacts_in_batches_and_retains_newest_records(self):
        store = JsonLinesStore(self.file_path, max_records=3, compaction_batch=2)
        for index in range(5):
            store.append(
                make_record(time.time() + index, temperature=float(index))
            )

        records = [
            json.loads(line)
            for line in Path(self.file_path).read_text().splitlines()
        ]
        self.assertEqual(len(records), 3)
        self.assertEqual(
            [record["temperatureC"] for record in records], [2.0, 3.0, 4.0]
        )

    def test_store_recovers_latest_records_after_restart(self):
        self.store.append(make_record(time.time()))

        restarted_store = JsonLinesStore(self.file_path)

        self.assertEqual(restarted_store.latest(), self.store.latest())


if __name__ == "__main__":
    unittest.main()
