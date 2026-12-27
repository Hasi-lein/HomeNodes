import unittest
from unittest.mock import patch

from device_client import read_client_status


class FakeResponse:
    status = 200

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def read(self, size):
        return b'{"client":{"clientId":"homenodes-ir-relay-env-01"}}'


class DeviceClientTests(unittest.TestCase):
    @patch("device_client.urlopen", return_value=FakeResponse())
    @patch("device_client.ssl.create_default_context")
    def test_calls_only_tls_verified_status_get(
        self, create_context, urlopen
    ):
        payload = read_client_status(
            "homenodes-ir-relay-env-01",
            "homenodes-ir-relay-env-01.local",
            443,
            "/certs/client.pem",
            "HomeNodes",
            "api-password",
        )

        request = urlopen.call_args.args[0]
        self.assertEqual(request.full_url, "https://homenodes-ir-relay-env-01.local:443/api/v1/status")
        self.assertEqual(request.method, "GET")
        self.assertEqual(
            request.get_header("Authorization"),
            "Basic SG9tZU5vZGVzOmFwaS1wYXNzd29yZA==",
        )
        create_context.assert_called_once_with(cafile="/certs/client.pem")
        self.assertEqual(urlopen.call_args.kwargs["context"], create_context.return_value)
        self.assertEqual(payload["client"]["clientId"], "homenodes-ir-relay-env-01")

    @patch("device_client.urlopen")
    def test_rejects_unexpected_hostname_before_network_request(self, urlopen):
        with self.assertRaisesRegex(ValueError, "Invalid discovered"):
            read_client_status(
                "homenodes-ir-relay-env-01",
                "attacker.example",
                443,
                "/certs/client.pem",
                "HomeNodes",
                "api-password",
            )
        urlopen.assert_not_called()


if __name__ == "__main__":
    unittest.main()
