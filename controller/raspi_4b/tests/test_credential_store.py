import secrets
import tempfile
import unittest
from pathlib import Path

from credential_store import EncryptedStateStore, InvalidPassphrase


MASTER_PASSPHRASE = "correct horse battery staple"
API_PASSWORD = "shared-esp-password"


class EncryptedStateStoreTests(unittest.TestCase):
    def setUp(self):
        self.temporary_directory = tempfile.TemporaryDirectory()
        self.path = Path(self.temporary_directory.name) / "state.enc"
        self.store = EncryptedStateStore(self.path)

    def tearDown(self):
        self.store.lock()
        self.temporary_directory.cleanup()

    def test_encrypts_client_settings_and_statuses_and_restores_after_unlock(self):
        self.store.initialize(MASTER_PASSPHRASE)
        self.store.ensure_clients(["esp32-one"])
        self.store.update_client_settings(
            "esp32-one",
            "HomeNodes",
            API_PASSWORD,
            90,
        )
        self.store.record_status(
            "esp32-one",
            {"client": {"clientId": "esp32-one"}},
            None,
            "2026-12-27T08:00:00+00:00",
        )
        encrypted = self.path.read_bytes()

        self.assertNotIn(API_PASSWORD.encode(), encrypted)
        self.assertNotIn(b'"clientId":"esp32-one"', encrypted)
        self.assertEqual(self.path.stat().st_mode & 0o777, 0o600)

        self.store.lock()
        self.store.unlock(MASTER_PASSPHRASE)

        self.assertEqual(
            self.store.client_credentials("esp32-one"),
            ("HomeNodes", API_PASSWORD),
        )
        self.assertEqual(
            self.store.client_settings("esp32-one")["refreshIntervalSeconds"],
            90,
        )
        self.assertEqual(
            self.store.statuses()["esp32-one"]["data"],
            {"client": {"clientId": "esp32-one"}},
        )

    def test_rejects_wrong_passphrase_and_short_initial_passphrase(self):
        self.store.initialize(MASTER_PASSPHRASE)
        self.store.lock()

        with self.assertRaises(InvalidPassphrase):
            self.store.unlock("wrong passphrase")
        with self.assertRaisesRegex(ValueError, "mindestens 16 Zeichen"):
            EncryptedStateStore(
                Path(self.temporary_directory.name) / "other.enc"
            ).initialize("too short")

    def test_status_update_is_not_visible_when_locked(self):
        self.store.initialize(MASTER_PASSPHRASE)
        self.store.lock()

        with self.assertRaisesRegex(RuntimeError, "locked"):
            self.store.statuses()

    def test_migrates_legacy_shared_credentials_to_discovered_clients(self):
        legacy_salt = secrets.token_bytes(16)
        legacy_key = self.store._derive_key(MASTER_PASSPHRASE, legacy_salt)
        self.store._write_encrypted_state(
            legacy_key,
            legacy_salt,
            {
                "apiUser": "HomeNodes",
                "apiPassword": API_PASSWORD,
                "statuses": {
                    "esp32-one": {
                        "data": {"client": {"clientId": "esp32-one"}}
                    }
                },
            },
        )

        self.store.unlock(MASTER_PASSPHRASE)
        self.store.ensure_clients(["esp32-one", "esp32-two"])

        self.assertEqual(
            self.store.client_credentials("esp32-one"),
            ("HomeNodes", API_PASSWORD),
        )
        self.assertEqual(
            self.store.client_credentials("esp32-two"),
            ("HomeNodes", API_PASSWORD),
        )
        self.assertEqual(
            self.store.statuses()["esp32-one"]["data"],
            {"client": {"clientId": "esp32-one"}},
        )
        self.store.lock()
        self.store.unlock(MASTER_PASSPHRASE)
        self.assertEqual(
            self.store.client_credentials("esp32-two"),
            ("HomeNodes", API_PASSWORD),
        )

    def test_legacy_credentials_remain_available_until_a_client_is_discovered(self):
        legacy_salt = secrets.token_bytes(16)
        legacy_key = self.store._derive_key(MASTER_PASSPHRASE, legacy_salt)
        self.store._write_encrypted_state(
            legacy_key,
            legacy_salt,
            {
                "apiUser": "HomeNodes",
                "apiPassword": API_PASSWORD,
                "statuses": {},
            },
        )

        self.store.unlock(MASTER_PASSPHRASE)
        self.store.ensure_clients([])
        self.assertTrue(self.store.is_unlocked)

        self.store.ensure_clients(["esp32-one"])
        self.assertEqual(
            self.store.client_credentials("esp32-one"),
            ("HomeNodes", API_PASSWORD),
        )


if __name__ == "__main__":
    unittest.main()
