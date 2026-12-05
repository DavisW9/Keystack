import queue
import tempfile
import time
import unittest
import hashlib
import io
import json
import tarfile
from pathlib import Path
from unittest import mock

from codex_cardputer.bridge import Bridge, decode, encode, install_codex


class FakeServer:
    def __init__(self):
        self.events = queue.Queue()
        self.responses = []
        self.rejects = []

    def initialize(self): pass
    def request(self, method, params):
        if method == "account/login/start":
            return {"verificationUrl": "https://auth.openai.com/codex/device", "userCode": "ABCD-1234"}
        return {"account": {"type": "chatgpt"}}
    def start_thread(self, cwd): return {"id": "thread-1"}
    def start_turn(self, thread_id, text): return {"id": "turn-1"}
    def interrupt(self, thread_id, turn_id): self.responses.append((thread_id, turn_id))
    def respond(self, request_id, result): self.responses.append((request_id, result))
    def reject_request(self, request_id, reason): self.rejects.append(request_id)
    def close(self): pass


class BridgeTests(unittest.TestCase):
    def setUp(self):
        self.server = FakeServer()
        self.output = queue.Queue()
        self.bridge = Bridge(self.server, lambda *args: self.output.put(args))
        self.temp = tempfile.TemporaryDirectory()
        self.bridge.sessions_path = Path(self.temp.name) / "sessions.json"
        self.bridge.start()

    def tearDown(self):
        self.bridge.close()
        self.temp.cleanup()

    def test_roundtrip_encoding(self):
        self.assertEqual(decode(encode("hello\n世界\t")), "hello\n世界\t")

    def test_thread_turn_and_interrupt(self):
        self.bridge.command("new", ["."])
        self.bridge.command("send", ["hello"])
        self.bridge.command("interrupt", [])
        self.assertIn(("thread-1", "turn-1"), self.server.responses)

    def test_login_exposes_official_url_and_code(self):
        self.bridge.command("login", [])
        messages = []
        while not self.output.empty(): messages.append(self.output.get())
        self.assertIn(("login", "https://auth.openai.com/codex/device", "ABCD-1234"), messages)

    def test_login_rejects_unexpected_address(self):
        with mock.patch.object(self.server, "request", return_value={"verificationUrl": "https://example.com/codex/device", "userCode": "ABCD-1234"}):
            self.bridge.command("login", [])
        messages = []
        while not self.output.empty(): messages.append(self.output.get())
        self.assertTrue(any(message[0] == "error" for message in messages))
        self.assertFalse(any(message[0] == "login" for message in messages))

    def test_approval_is_explicit_and_preserves_context(self):
        self.server.events.put({"id": 8, "method": "item/commandExecution/requestApproval", "params": {"command": "pwd", "cwd": "/tmp"}})
        while True:
            event = self.output.get(timeout=2)
            if event[0] == "approval": break
        self.assertIn('"command": "pwd"', event[3])
        self.bridge.command("approve", ["8", "invalid"])
        self.assertEqual(self.server.responses, [])
        self.bridge.command("approve", ["8", "decline"])
        self.assertEqual(self.server.responses, [(8, {"decision": "decline"})])

    def test_unsupported_request_is_rejected(self):
        self.server.events.put({"id": 9, "method": "unexpected", "params": {}})
        deadline = time.monotonic() + 2
        while not self.server.rejects and time.monotonic() < deadline:
            time.sleep(.01)
        self.assertEqual(self.server.rejects, [9])

    def test_session_list_is_isolated_by_execution_host(self):
        self.bridge.command("new", ["."])
        self.bridge.target = "user@host"
        self.bridge.command("sessions", [])
        messages = []
        while not self.output.empty(): messages.append(self.output.get())
        self.assertIn(("sessions",), messages)

    def test_file_approval_without_diff_cannot_be_accepted(self):
        self.server.events.put({"id": 11, "method": "item/fileChange/requestApproval", "params": {"itemId": "missing"}})
        while True:
            event = self.output.get(timeout=2)
            if event[0] == "approval": break
        self.assertEqual(event[4], "no")
        self.bridge.command("approve", ["11", "accept"])
        self.assertEqual(self.server.responses, [])
        self.bridge.command("approve", ["11", "decline"])
        self.assertEqual(self.server.responses[0][1], {"decision": "decline"})

    def test_pairing_requires_explicit_confirmation_and_can_revoke(self):
        self.bridge.ssh_dir = Path(self.temp.name) / "ssh"
        def run(args, **kwargs):
            if args[0] == "ssh-keygen" and "-t" in args:
                key = Path(args[args.index("-f") + 1])
                key.write_text("private")
                key.with_suffix(".pub").write_text("ssh-ed25519 AAAA device")
                return subprocess.CompletedProcess(args, 0, "", "")
            if args[0] == "ssh-keyscan":
                return subprocess.CompletedProcess(args, 0, "host.local ssh-ed25519 AAAA\n", "")
            return subprocess.CompletedProcess(args, 0, "256 SHA256:example host (ED25519)\n", "")
        import subprocess
        with mock.patch("subprocess.run", side_effect=run):
            self.bridge.command("pair-begin", ["user@host.local"])
            known = self.bridge.ssh_dir / "known_hosts"
            self.assertFalse(known.exists())
            self.bridge.command("pair-confirm", [])
            self.assertIn("host.local ssh-ed25519 AAAA", known.read_text())
            self.bridge.command("pair-revoke", ["user@host.local"])
            self.assertEqual(known.read_text(), "")
            self.assertTrue((self.bridge.ssh_dir / "id_ed25519").exists())


class InstallerTests(unittest.TestCase):
    def test_download_is_verified_before_install(self):
        archive_data = io.BytesIO()
        with tarfile.open(fileobj=archive_data, mode="w:gz") as tar:
            info = tarfile.TarInfo("codex-aarch64-unknown-linux-musl")
            info.size = 6
            tar.addfile(info, io.BytesIO(b"binary"))
        data = archive_data.getvalue()
        asset = {"name": "codex-aarch64-unknown-linux-musl.tar.gz", "digest": "sha256:" + hashlib.sha256(data).hexdigest(), "size": len(data), "browser_download_url": "https://github.com/openai/codex/releases/download/v1/codex-aarch64-unknown-linux-musl.tar.gz"}
        class Response(io.BytesIO):
            headers = {}
        def open_url(request, timeout):
            return Response(json.dumps({"assets": [asset]}).encode() if "api.github.com" in request.full_url else data)
        with tempfile.TemporaryDirectory() as home, mock.patch("pathlib.Path.home", return_value=Path(home)), mock.patch("platform.system", return_value="Linux"), mock.patch("platform.machine", return_value="aarch64"), mock.patch("urllib.request.urlopen", side_effect=open_url):
            path = Path(install_codex(lambda *args: None))
            self.assertEqual(path.read_bytes(), b"binary")
            self.assertEqual(path.stat().st_mode & 0o777, 0o700)
            asset["digest"] = "sha256:" + "0" * 64
            with self.assertRaisesRegex(ValueError, "checksum"):
                install_codex(lambda *args: None)
            self.assertEqual(path.read_bytes(), b"binary")
