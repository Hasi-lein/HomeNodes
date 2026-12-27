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

    def test_encrypts_credentials_and_statuses_and_restores_them_after_unlock(self):
        self.store.initialize(MASTER_PASSPHRASE, "HomeNodes", API_PASSWORD)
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
            self.store.credentials(),
            ("HomeNodes", API_PASSWORD),
        )
        self.assertEqual(
            self.store.statuses()["esp32-one"]["data"],
            {"client": {"clientId": "esp32-one"}},
        )

    def test_rejects_wrong_passphrase_and_short_initial_passphrase(self):
        self.store.initialize(MASTER_PASSPHRASE, "HomeNodes", API_PASSWORD)
        self.store.lock()

        with self.assertRaises(InvalidPassphrase):
            self.store.unlock("wrong passphrase")
        with self.assertRaisesRegex(ValueError, "mindestens 16 Zeichen"):
            EncryptedStateStore(
                Path(self.temporary_directory.name) / "other.enc"
            ).initialize("too short", "HomeNodes", API_PASSWORD)

    def test_status_update_is_not_visible_when_locked(self):
        self.store.initialize(MASTER_PASSPHRASE, "HomeNodes", API_PASSWORD)
        self.store.lock()

        with self.assertRaisesRegex(RuntimeError, "locked"):
            self.store.statuses()


if __name__ == "__main__":
    unittest.main()
