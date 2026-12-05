"""Opt-in integration checks against an installed Codex CLI."""

import os
import queue
import tempfile
import time
import unittest

from codex_cardputer.client import AppServer


@unittest.skipUnless(os.environ.get("CODEX_LIVE_TEST") == "1", "set CODEX_LIVE_TEST=1 to run")
class LiveServerTest(unittest.TestCase):
    def test_initialize_and_account_status(self):
        with AppServer() as client:
            self.assertIn("userAgent", client.initialize())
            status = client.request("account/read", {"refreshToken": False})
            self.assertIn("requiresOpenaiAuth", status)


@unittest.skipUnless(os.environ.get("CODEX_LIVE_TURN") == "1", "set CODEX_LIVE_TURN=1 to run a model turn")
class LiveTurnTest(unittest.TestCase):
    def test_turn_streams_and_thread_resumes(self):
        with tempfile.TemporaryDirectory(prefix="codex-cp0-test-") as project, AppServer() as client:
            client.initialize()
            thread = client.start_thread(project)
            turn = client.start_turn(thread["id"], "Reply with the single word READY. Do not use any tools.")
            self.assertTrue(turn["id"])
            text = ""
            deadline = time.monotonic() + 100
            completed = None
            while time.monotonic() < deadline:
                try:
                    event = client.events.get(timeout=1)
                except queue.Empty:
                    continue
                method = event.get("method")
                if "id" in event:
                    client.reject_request(event["id"], "No tools are needed for this test")
                elif method == "item/agentMessage/delta":
                    text += event.get("params", {}).get("delta", "")
                elif method == "turn/completed":
                    completed = event.get("params", {}).get("turn", {}).get("status")
                    break
            self.assertEqual(completed, "completed")
            self.assertIn("READY", text.upper())
            self.assertEqual(client.resume_thread(thread["id"])["id"], thread["id"])


if __name__ == "__main__":
    unittest.main()
