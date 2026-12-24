import base64
import ssl
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from app import create_app


CLIENT_ID = "homenodes-ir-relay-env-01"
CERTIFICATE_PEM = (
    b"-----BEGIN CERTIFICATE-----\n"
    b"ZmFrZQ==\n"
    b"-----END CERTIFICATE-----\n"
)


class FakeDiscovery:
    def snapshot(self):
        return {
            CLIENT_ID: {
                "id": CLIENT_ID,
                "hostname": f"{CLIENT_ID}.local",
                "port": 443,
                "addresses": ["192.168.1.12"],
            }
        }


class ClientDashboardTests(unittest.TestCase):
    def setUp(self):
        self.temporary_directory = tempfile.TemporaryDirectory()
        self.certificate_directory = Path(self.temporary_directory.name)
        self.app = create_app(
            discovery=FakeDiscovery(),
            certificate_directory=self.certificate_directory,
            upload_password="test-upload-password",
        )
        self.client = self.app.test_client()

    def tearDown(self):
        self.temporary_directory.cleanup()

    def test_dashboard_is_served(self):
        response = self.client.get("/")

        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Gefundene Clients", response.data)

    def upload(self, authorization=None, origin="https://localhost"):
        headers = {"Origin": origin}
        if authorization is not None:
            encoded = base64.b64encode(
                f"controller:{authorization}".encode()
            ).decode()
            headers["Authorization"] = f"Basic {encoded}"
        return self.client.post(
            f"/api/v1/clients/{CLIENT_ID}/certificate",
            data={"certificate": (bytes_file(), "client.pem")},
            headers=headers,
            content_type="multipart/form-data",
        )

    def test_lists_discovered_client_and_certificate_state(self):
        response = self.client.get("/api/v1/clients")

        self.assertEqual(response.status_code, 200)
        result = response.get_json()
        self.assertEqual(result["clients"][0]["hostname"], f"{CLIENT_ID}.local")
        self.assertEqual(result["clients"][0]["addresses"], ["192.168.1.12"])
        self.assertFalse(result["clients"][0]["certificateUploaded"])

    @patch("app.ssl.SSLContext.load_verify_locations")
    def test_uploads_public_certificate_only_after_authentication(
        self, load_verify_locations
    ):
        response = self.upload(authorization="test-upload-password")

        self.assertEqual(response.status_code, 200)
        self.assertTrue(
            (self.certificate_directory / f"{CLIENT_ID}.pem").is_file()
        )
        self.assertEqual(
            (self.certificate_directory / f"{CLIENT_ID}.pem").read_bytes(),
            CERTIFICATE_PEM,
        )
        load_verify_locations.assert_called_once()

    def test_rejects_missing_authentication_and_cross_origin_uploads(self):
        unauthenticated = self.upload()
        cross_origin = self.upload(
            authorization="test-upload-password",
            origin="https://attacker.example",
        )

        self.assertEqual(unauthenticated.status_code, 401)
        self.assertEqual(cross_origin.status_code, 403)
        self.assertEqual(list(self.certificate_directory.iterdir()), [])

    @patch("app.ssl.SSLContext.load_verify_locations")
    def test_rejects_private_keys_and_invalid_certificates(
        self, load_verify_locations
    ):
        private_key_response = self.client.post(
            f"/api/v1/clients/{CLIENT_ID}/certificate",
            data={
                "certificate": (
                    bytes_file(
                        b"-----BEGIN PRIVATE KEY-----\nZmFrZQ==\n"
                        b"-----END PRIVATE KEY-----\n"
                    ),
                    "client.pem",
                )
            },
            headers={
                "Authorization": self.authorization_header(),
                "Origin": "https://localhost",
            },
            content_type="multipart/form-data",
        )
        load_verify_locations.side_effect = ssl.SSLError("invalid certificate")
        invalid_certificate_response = self.upload(
            authorization="test-upload-password"
        )

        self.assertEqual(private_key_response.status_code, 400)
        self.assertEqual(invalid_certificate_response.status_code, 400)
        self.assertEqual(list(self.certificate_directory.iterdir()), [])

    def test_only_currently_discovered_clients_can_receive_certificates(self):
        response = self.client.post(
            "/api/v1/clients/not-discovered/certificate",
            data={"certificate": (bytes_file(), "client.pem")},
            headers={
                "Authorization": self.authorization_header(),
                "Origin": "https://localhost",
            },
            content_type="multipart/form-data",
        )

        self.assertEqual(response.status_code, 404)

    def authorization_header(self):
        encoded = base64.b64encode(
            b"controller:test-upload-password"
        ).decode()
        return f"Basic {encoded}"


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


def bytes_file(content=CERTIFICATE_PEM):
    return BytesFile(content)


if __name__ == "__main__":
    unittest.main()
