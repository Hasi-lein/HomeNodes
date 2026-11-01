import tempfile
import unittest
from unittest.mock import patch

from camera_client import Esp32CameraApi


class CameraApiConfigurationTests(unittest.TestCase):
    def setUp(self):
        self.temporary_file = tempfile.NamedTemporaryFile()
        self.temporary_file.write(
            b"-----BEGIN CERTIFICATE-----\n"
            b"MIIB\n"
            b"-----END CERTIFICATE-----\n"
        )
        self.temporary_file.flush()

    def tearDown(self):
        self.temporary_file.close()

    def test_requires_https_status_url_and_credentials(self):
        for status_url, username, password in (
            ("http://camera.local/api/v1/status", "user", "pass"),
            ("https://camera.local/api/v1/camera", "user", "pass"),
            ("https://camera.local/api/v1/status?x=1", "user", "pass"),
            ("https://camera.local/api/v1/status", "", "pass"),
        ):
            with self.subTest(status_url=status_url, username=username):
                with self.assertRaises(ValueError):
                    Esp32CameraApi(
                        status_url,
                        username,
                        password,
                        self.temporary_file.name,
                    )

    def test_rejects_api_paths_outside_the_camera_allowlist(self):
        with patch("camera_client.ssl.create_default_context"):
            client = Esp32CameraApi(
                "https://camera.local/api/v1/status",
                "user",
                "pass",
                self.temporary_file.name,
            )

        with self.assertRaises(ValueError):
            client.request("https://example.invalid/", "POST", {})
        with self.assertRaises(ValueError):
            client.request("/api/v1/status", "POST", {})

    def test_reads_status_from_the_camera_status_endpoint(self):
        with patch("camera_client.ssl.create_default_context"):
            client = Esp32CameraApi(
                "https://camera.local/api/v1/status",
                "user",
                "pass",
                self.temporary_file.name,
            )
        with patch.object(client, "request", return_value={"client": {}}) as request:
            self.assertEqual(client.read_status(), {"client": {}})
        request.assert_called_once_with("/api/v1/status")


if __name__ == "__main__":
    unittest.main()
