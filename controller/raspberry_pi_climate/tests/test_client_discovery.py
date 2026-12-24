import unittest

from client_discovery import MdnsClientDiscovery, client_id_from_hostname


class FakeServiceInfo:
    server = "homenodes-ir-relay-env-01.local."
    port = 443


class FakeZeroconf:
    def get_service_info(self, service_type, name, timeout):
        self.request = (service_type, name, timeout)
        return FakeServiceInfo()


class ClientDiscoveryTests(unittest.TestCase):
    def test_extracts_only_single_label_local_client_hostnames(self):
        self.assertEqual(
            client_id_from_hostname("homenodes-ir-relay-env-01.local."),
            "homenodes-ir-relay-env-01",
        )
        self.assertIsNone(client_id_from_hostname("192.168.1.12"))
        self.assertIsNone(client_id_from_hostname("unknown.example.com"))
        self.assertIsNone(
            client_id_from_hostname("nested.homenodes.local")
        )

    def test_add_and_remove_https_service(self):
        discovery = MdnsClientDiscovery()
        zeroconf = FakeZeroconf()

        discovery.add_service(
            zeroconf, "_https._tcp.local.", "homenodes-ir-relay-env-01"
        )

        self.assertEqual(
            discovery.snapshot(),
            {
                "homenodes-ir-relay-env-01": {
                    "id": "homenodes-ir-relay-env-01",
                    "hostname": "homenodes-ir-relay-env-01.local",
                    "port": 443,
                }
            },
        )
        discovery.remove_service(
            zeroconf, "_https._tcp.local.", "homenodes-ir-relay-env-01"
        )
        self.assertEqual(discovery.snapshot(), {})


if __name__ == "__main__":
    unittest.main()
