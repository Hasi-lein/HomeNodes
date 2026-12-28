import unittest
from unittest.mock import Mock, patch

from device_client import MdnsHTTPSConnection, read_client_status


CLIENT_ID = "homenodes-ir-relay-env-01"
HOSTNAME = f"{CLIENT_ID}.local"
STATUS_BODY = b'{"client":{"clientId":"homenodes-ir-relay-env-01"}}'


class FakeResponse:
    status = 200

    def read(self, size):
        self.requested_size = size
        return STATUS_BODY


class DeviceClientTests(unittest.TestCase):
    @patch("device_client.MdnsHTTPSConnection")
    @patch("device_client.ssl.create_default_context")
    def test_calls_only_verified_status_get_using_discovered_address(
        self, create_context, connection_class
    ):
        connection = connection_class.return_value
        connection.getresponse.return_value = FakeResponse()

        payload = read_client_status(
            CLIENT_ID,
            HOSTNAME,
            443,
            ["192.168.1.12"],
            "/certs/client.pem",
            "HomeNodes",
            "api-password",
        )

        create_context.assert_called_once_with(cafile="/certs/client.pem")
        connection_class.assert_called_once_with(
            HOSTNAME,
            443,
            "192.168.1.12",
            timeout=6.0,
            context=create_context.return_value,
        )
        connection.request.assert_called_once_with(
            "GET",
            "/api/v1/status",
            headers={
                "Accept": "application/json",
                "Authorization": "Basic SG9tZU5vZGVzOmFwaS1wYXNzd29yZA==",
            },
        )
        connection.close.assert_called_once()
        self.assertEqual(payload["client"]["clientId"], CLIENT_ID)

    @patch("device_client.socket.create_connection")
    def test_connects_to_discovered_ip_but_uses_hostname_for_tls(self, create_socket):
        raw_socket = Mock()
        create_socket.return_value = raw_socket
        tls_socket = Mock()
        context = Mock()
        context.wrap_socket.return_value = tls_socket
        connection = MdnsHTTPSConnection(
            HOSTNAME,
            443,
            "192.168.1.12",
            timeout=4.0,
            context=context,
        )

        connection.connect()

        create_socket.assert_called_once_with(
            ("192.168.1.12", 443),
            4.0,
            None,
        )
        context.wrap_socket.assert_called_once_with(
            raw_socket,
            server_hostname=HOSTNAME,
        )
        self.assertIs(connection.sock, tls_socket)

    def test_rejects_unexpected_hostname_and_invalid_addresses(self):
        with self.assertRaisesRegex(ValueError, "Invalid discovered"):
            read_client_status(
                CLIENT_ID,
                "attacker.example",
                443,
                ["192.168.1.12"],
                "/certs/client.pem",
                "HomeNodes",
                "api-password",
            )
        with self.assertRaisesRegex(ValueError, "Invalid discovered client address"):
            read_client_status(
                CLIENT_ID,
                HOSTNAME,
                443,
                ["not-an-ip"],
                "/certs/client.pem",
                "HomeNodes",
                "api-password",
            )

    @patch("device_client.MdnsHTTPSConnection")
    @patch("device_client.ssl.create_default_context")
    def test_tries_next_discovered_address_after_connection_failure(
        self, _create_context, connection_class
    ):
        first_connection = Mock()
        first_connection.request.side_effect = OSError("address unavailable")
        second_connection = Mock()
        second_connection.getresponse.return_value = FakeResponse()
        connection_class.side_effect = [first_connection, second_connection]

        payload = read_client_status(
            CLIENT_ID,
            HOSTNAME,
            443,
            ["192.168.1.12", "192.168.1.13"],
            "/certs/client.pem",
            "HomeNodes",
            "api-password",
        )

        self.assertEqual(payload["client"]["clientId"], CLIENT_ID)
        first_connection.close.assert_called_once()
        second_connection.close.assert_called_once()
        self.assertEqual(
            [entry.args[2] for entry in connection_class.call_args_list],
            ["192.168.1.12", "192.168.1.13"],
        )


if __name__ == "__main__":
    unittest.main()
