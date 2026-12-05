import pathlib
import sys
import unittest

from codex_cardputer.client import AppServer, CodexError

FAKE = pathlib.Path(__file__).with_name("fake_server.py")


class ClientTests(unittest.TestCase):
    def setUp(self):
        self.client = AppServer((sys.executable, str(FAKE)))

    def tearDown(self):
        self.client.close()

    def test_request_and_notification_are_dispatched(self):
        result = self.client.request("notification", {"a": 1})
        self.assertEqual(result["params"], {"a": 1})
        self.assertEqual(self.client.events.get(timeout=2)["params"]["delta"], "hello")

    def test_server_errors_surface(self):
        with self.assertRaisesRegex(CodexError, "expected failure"):
            self.client.request("fail")

    def test_disconnect_unblocks_request(self):
        with self.assertRaisesRegex(CodexError, "exited"):
            self.client.request("exit", timeout=2)


if __name__ == "__main__":
    unittest.main()
