import unittest
from unittest.mock import Mock, patch

from device_client import (
    MdnsHTTPSConnection,
    read_client_status,
    write_client_actuator_setting,
    write_client_schedule,
)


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

    @patch("device_client.MdnsHTTPSConnection")
    @patch("device_client.ssl.create_default_context")
    def test_posts_only_schedule_rules_over_verified_https(
        self, create_context, connection_class
    ):
        connection = connection_class.return_value
        connection.getresponse.return_value = FakeResponse()
        rules = [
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

        payload = write_client_schedule(
            CLIENT_ID,
            HOSTNAME,
            443,
            ["192.168.1.12"],
            "/certs/client.pem",
            "HomeNodes",
            "api-password",
            rules,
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
            "POST",
            "/api/v1/settings",
            body=(
                b'{"scheduleRules":[{"startTime":"18:00","endTime":"22:00",'
                b'"operatingMode":"off"},{"startTime":"19:00",'
                b'"endTime":"19:30","operatingMode":"auto",'
                b'"runOnDurationMinutes":2}]}'
            ),
            headers={
                "Accept": "application/json",
                "Authorization": "Basic SG9tZU5vZGVzOmFwaS1wYXNzd29yZA==",
                "Content-Type": "application/json",
            },
        )
        connection.close.assert_called_once()
        self.assertEqual(payload["client"]["clientId"], CLIENT_ID)

    def test_rejects_invalid_schedule_rules_before_network_access(self):
        invalid_rules = [
            [{"startTime": "06:00", "endTime": "06:00", "operatingMode": "on"}],
            [
                {
                    "startTime": "06:00",
                    "endTime": "07:00",
                    "operatingMode": "off",
                    "runOnDurationMinutes": 5,
                }
            ],
            [
                {
                    "startTime": "06:00",
                    "endTime": "07:00",
                    "operatingMode": "auto",
                    "runOnDurationMinutes": True,
                }
            ],
            [
                {
                    "startTime": "06:00",
                    "endTime": "07:00",
                    "operatingMode": "auto",
                    "unexpected": True,
                }
            ],
            [
                {
                    "startTime": "06:00",
                    "endTime": "07:00",
                    "operatingMode": "auto",
                }
            ]
            * 9,
        ]
        for rules in invalid_rules:
            with self.subTest(rules=rules), patch(
                "device_client.MdnsHTTPSConnection"
            ) as connection_class:
                with self.assertRaises(ValueError):
                    write_client_schedule(
                        CLIENT_ID,
                        HOSTNAME,
                        443,
                        ["192.168.1.12"],
                        "/certs/client.pem",
                        "HomeNodes",
                        "api-password",
                        rules,
                    )
                connection_class.assert_not_called()

    @patch("device_client.MdnsHTTPSConnection")
    @patch("device_client.ssl.create_default_context")
    def test_writes_enum_and_integer_actuator_settings_to_supported_endpoints(
        self, _create_context, connection_class
    ):
        connection = connection_class.return_value
        connection.getresponse.return_value = FakeResponse()

        write_client_actuator_setting(
            CLIENT_ID,
            HOSTNAME,
            443,
            ["192.168.1.12"],
            "/certs/client.pem",
            "HomeNodes",
            "api-password",
            "mode",
            "off",
        )
        write_client_actuator_setting(
            CLIENT_ID,
            HOSTNAME,
            443,
            ["192.168.1.12"],
            "/certs/client.pem",
            "HomeNodes",
            "api-password",
            "defaultRunOnDurationMinutes",
            15,
        )

        self.assertEqual(
            [
                (call.args[0], call.args[1], call.kwargs["body"])
                for call in connection.request.call_args_list
            ],
            [
                ("POST", "/api/v1/light", b'{"mode":"off"}'),
                (
                    "POST",
                    "/api/v1/settings",
                    b'{"defaultRunOnDurationMinutes":15}',
                ),
            ],
        )

    def test_rejects_unsupported_or_out_of_range_actuator_settings(self):
        for setting_id, value in (
            ("mode", "standby"),
            ("defaultRunOnDurationMinutes", True),
            ("defaultRunOnDurationMinutes", 1441),
            ("scheduleRules", []),
        ):
            with self.subTest(setting_id=setting_id, value=value):
                with patch(
                    "device_client.MdnsHTTPSConnection"
                ) as connection_class:
                    with self.assertRaises(ValueError):
                        write_client_actuator_setting(
                            CLIENT_ID,
                            HOSTNAME,
                            443,
                            ["192.168.1.12"],
                            "/certs/client.pem",
                            "HomeNodes",
                            "api-password",
                            setting_id,
                            value,
                        )
                    connection_class.assert_not_called()


if __name__ == "__main__":
    unittest.main()
