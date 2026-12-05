"""Line-oriented local bridge between the LVGL client and Codex app-server.

Messages are TAB-separated UTF-8 strings encoded as base64. The bridge runs as
the same user as the UI and communicates only over inherited pipes.
"""
import base64
import hashlib
import json
import os
import platform
import posixpath
import queue
import re
import shutil
import stat
import subprocess
import tempfile
import sys
import tarfile
import threading
import urllib.request
import urllib.parse
from pathlib import Path

from .client import AppServer, CodexError


def encode(value):
    return base64.b64encode(str(value).encode("utf-8")).decode("ascii")


def decode(value):
    return base64.b64decode(value, validate=True).decode("utf-8")


def codex_executable():
    override = os.environ.get("CARDPUTER_CODEX")
    if override:
        return override
    installed = Path.home() / ".local/share/codex-cardputer/bin/codex"
    return str(installed) if installed.is_file() else (shutil.which("codex") or "codex")


def install_codex(emit):
    if platform.system() != "Linux" or platform.machine() not in ("aarch64", "arm64"):
        raise ValueError("Automatic installation requires ARM64 Linux")
    request = urllib.request.Request("https://api.github.com/repos/openai/codex/releases/latest", headers={"User-Agent": "codex-cardputer"})
    with urllib.request.urlopen(request, timeout=30) as response:
        release = json.load(response)
    name = "codex-aarch64-unknown-linux-musl.tar.gz"
    asset = next((a for a in release.get("assets", []) if a.get("name") == name), None)
    if not asset or not str(asset.get("digest", "")).startswith("sha256:"):
        raise ValueError("Official release has no SHA-256 digest for the ARM64 archive")
    url = asset.get("browser_download_url", "")
    if not url.startswith("https://github.com/openai/codex/releases/download/"):
        raise ValueError("Unexpected release download URL")
    target_dir = Path.home() / ".local/share/codex-cardputer/bin"
    target_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".install-", dir=target_dir) as temporary:
        archive = Path(temporary) / name
        digest = hashlib.sha256()
        last_percent = -10
        request = urllib.request.Request(url, headers={"User-Agent": "codex-cardputer"})
        with urllib.request.urlopen(request, timeout=60) as response, archive.open("wb") as dest:
            total = int(response.headers.get("Content-Length") or asset.get("size") or 0)
            received = 0
            while True:
                block = response.read(1024 * 256)
                if not block:
                    break
                dest.write(block)
                digest.update(block)
                received += len(block)
                percent = int(received * 100 / total) if total else 0
                if percent >= last_percent + 10:
                    emit("progress", f"Downloading Codex {percent}%")
                    last_percent = percent
        if digest.hexdigest() != asset["digest"][7:].lower():
            raise ValueError("Codex archive checksum did not match the official release")
        with tarfile.open(archive, "r:gz") as tar:
            members = tar.getmembers()
            if len(members) != 1 or members[0].name != "codex-aarch64-unknown-linux-musl" or not members[0].isfile():
                raise ValueError("Unexpected archive contents")
            with tar.extractfile(members[0]) as source, (Path(temporary) / "codex").open("wb") as dest:
                shutil.copyfileobj(source, dest)
        binary = Path(temporary) / "codex"
        binary.chmod(stat.S_IRUSR | stat.S_IWUSR | stat.S_IXUSR)
        os.replace(binary, target_dir / "codex")
    return str(target_dir / "codex")


class Bridge:
    def __init__(self, server, emit):
        self.server = server
        self.emit = emit
        self.thread_id = None
        self.turn_id = None
        self.pending = {}
        self.items = {}
        self.lock = threading.RLock()
        self.stop = threading.Event()
        self.event_thread = None
        self.target = "local"
        self.installing = False
        self.pairing = None
        self.ssh_dir = Path.home() / ".local/share/codex-cardputer/ssh"
        state_root = Path(os.environ.get("XDG_STATE_HOME", Path.home() / ".local/state"))
        self.sessions_path = state_root / "codex-cardputer" / "sessions.json"

    def sessions(self):
        try:
            value = json.loads(self.sessions_path.read_text(encoding="utf-8"))
            return [v for v in value if isinstance(v, dict) and isinstance(v.get("id"), str) and isinstance(v.get("cwd"), str)] if isinstance(value, list) else []
        except (OSError, ValueError):
            return []

    def save_session(self, thread_id, cwd):
        self.sessions_path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        entries = [s for s in self.sessions() if s["id"] != thread_id]
        entries.insert(0, {"id": thread_id, "cwd": cwd, "target": self.target})
        fd, filename = tempfile.mkstemp(dir=self.sessions_path.parent, prefix=".sessions-")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as stream:
                json.dump(entries[:50], stream, ensure_ascii=False)
            os.replace(filename, self.sessions_path)
        finally:
            if os.path.exists(filename):
                os.unlink(filename)

    def start(self):
        self.server.initialize()
        self.stop.clear()
        self.event_thread = threading.Thread(target=self._events, args=(self.server,), daemon=True)
        self.event_thread.start()
        status = self.server.request("account/read", {"refreshToken": False})
        self.emit("account", "signed-in" if status.get("account") else "sign-in-required")
        self.emit("ready", "")

    def disconnect(self):
        self.stop.set()
        old = self.server
        self.server = None
        if old:
            old.close()
        if self.event_thread and self.event_thread.is_alive():
            self.event_thread.join(timeout=3)
        self.event_thread = None
        self.stop.clear()
        with self.lock:
            self.thread_id = None
            self.turn_id = None
            self.pending.clear()
            self.items.clear()

    def connect(self, target):
        if target != "local":
            self.validate_target(target)
        with self.lock:
            if self.turn_id:
                raise ValueError("Stop the current turn before switching computers")
        self.disconnect()
        self.target = target
        command = ((codex_executable(), "app-server") if target == "local" else
                   ("ssh", "-oBatchMode=yes", "-oStrictHostKeyChecking=yes", "-oConnectTimeout=10", "-oIdentitiesOnly=yes", "-oGlobalKnownHostsFile=/dev/null", "-oUserKnownHostsFile=" + str(self.ssh_dir / "known_hosts"), "-i", str(self.ssh_dir / "id_ed25519"), target, 'PATH="$HOME/.local/bin:$PATH"; export PATH; exec codex app-server'))
        self.server = AppServer(command)
        try:
            self.start()
        except Exception:
            self.server.close()
            self.server = None
            raise
        self.emit("location", target)

    @staticmethod
    def validate_target(target):
        if not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.-]*@[A-Za-z0-9][A-Za-z0-9.-]*", target):
            raise ValueError("Use an SSH target such as user@computer.local")

    def pair_begin(self, target):
        self.validate_target(target)
        host = target.split("@", 1)[1]
        self.ssh_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        key = self.ssh_dir / "id_ed25519"
        if not key.exists():
            subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", "codex-cardputer", "-f", str(key)], check=True, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=30)
        public_key = key.with_suffix(".pub").read_text(encoding="utf-8").strip()
        scanned = subprocess.run(["ssh-keyscan", "-T", "10", "-t", "ed25519", host], check=True, capture_output=True, text=True, timeout=15).stdout
        lines = [line for line in scanned.splitlines() if line and not line.startswith("#") and len(line.split()) == 3 and line.split()[1] == "ssh-ed25519"]
        if not lines:
            raise ValueError("No Ed25519 SSH host key received")
        line = lines[0]
        fingerprint = subprocess.run(["ssh-keygen", "-lf", "-", "-E", "sha256"], input=line + "\n", capture_output=True, text=True, check=True, timeout=10).stdout.strip()
        known = self.ssh_dir / "known_hosts"
        existing = known.read_text(encoding="utf-8").splitlines() if known.exists() else []
        for old in existing:
            if old.split() and host in old.split()[0].split(",") and old != line:
                raise ValueError("Host key changed. Revoke the old pairing and verify the new fingerprint")
        self.pairing = (target, line)
        self.emit("pair-review", target, fingerprint, public_key)

    def pair_confirm(self):
        if not self.pairing:
            raise ValueError("No pending pairing")
        target, line = self.pairing
        known = self.ssh_dir / "known_hosts"
        existing = known.read_text(encoding="utf-8").splitlines() if known.exists() else []
        if line not in existing:
            fd = os.open(known, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
            with os.fdopen(fd, "a", encoding="utf-8") as stream:
                stream.write(line + "\n")
        self.pairing = None
        self.emit("paired", target)

    def pair_revoke(self, target):
        self.validate_target(target)
        with self.lock:
            if self.target == target and self.turn_id:
                raise ValueError("Stop the current turn before revoking this host")
        disconnected = self.target == target and self.server is not None
        if disconnected:
            self.disconnect()
        host = target.split("@", 1)[1]
        known = self.ssh_dir / "known_hosts"
        if known.exists():
            lines = known.read_text(encoding="utf-8").splitlines()
            remaining = [line for line in lines if not line.split() or host not in line.split()[0].split(",")]
            fd, temporary = tempfile.mkstemp(dir=self.ssh_dir, prefix=".known-")
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as stream:
                    stream.write("".join(line + "\n" for line in remaining))
                os.replace(temporary, known)
            finally:
                if os.path.exists(temporary):
                    os.unlink(temporary)
        self.emit("revoked", target, "yes" if disconnected else "no")

    def _events(self, server):
        while not self.stop.is_set():
            try:
                event = server.events.get(timeout=0.2)
            except queue.Empty:
                continue
            method = event.get("method", "")
            params = event.get("params") or {}
            if "id" in event:
                if method in ("item/commandExecution/requestApproval", "item/fileChange/requestApproval"):
                    key = str(event["id"])
                    with self.lock:
                        item = self.items.get(params.get("itemId"))
                        reviewable = (bool(item and item.get("changes")) if method == "item/fileChange/requestApproval" else bool(params.get("command") or params.get("networkApprovalContext") or item))
                        if params.get("kind") == "writeStdin" and not params.get("command"):
                            reviewable = False
                    detail = json.dumps({"request": params, "item": item}, ensure_ascii=False, indent=2)
                    if len(detail.encode("utf-8")) > 20000:
                        reviewable = False
                        detail = "Request too large to review here. Deny it and review on the host."
                    elif not reviewable:
                        detail += "\nFull file changes unavailable; this request can only be denied."
                    with self.lock:
                        self.pending[key] = (event["id"], reviewable)
                    self.emit("approval", key, method, detail, "yes" if reviewable else "no")
                else:
                    server.reject_request(event["id"], "This client cannot handle this request")
                    self.emit("error", f"Unsupported Codex request: {method}")
            elif method == "item/agentMessage/delta":
                self.emit("delta", params.get("delta", ""))
            elif method == "item/started":
                item = params.get("item") or {}
                if item.get("id"):
                    with self.lock:
                        self.items[item["id"]] = item
                        if len(self.items) > 64:
                            self.items.pop(next(iter(self.items)))
                if item.get("type") != "agentMessage":
                    self.emit("activity", item.get("type", "working"))
            elif method == "item/fileChange/patchUpdated":
                with self.lock:
                    self.items[params.get("itemId")] = {"type": "fileChange", "changes": params.get("changes", [])}
            elif method == "turn/completed":
                turn = params.get("turn") or {}
                with self.lock:
                    self.turn_id = None
                self.emit("completed", turn.get("status", "unknown"), json.dumps(turn.get("error"), ensure_ascii=False))
            elif method == "account/login/completed":
                self.emit("login-completed", "ok" if params.get("success") else str(params.get("error") or "failed"))
            elif method == "client/disconnected":
                self.emit("error", "Codex app-server disconnected", "disconnect")
                return

    def command(self, action, args):
        try:
            if action == "install":
                if self.server is not None or self.installing:
                    raise ValueError("Codex is already running")
                self.installing = True
                try:
                    executable = install_codex(self.emit)
                    self.server = AppServer((executable, "app-server"))
                    self.target = "local"
                    self.start()
                    self.emit("progress", "Codex installed")
                finally:
                    self.installing = False
            elif action == "connect":
                self.connect(args[0])
            elif action == "pair-begin":
                self.pair_begin(args[0])
            elif action == "pair-confirm":
                self.pair_confirm()
            elif action == "pair-revoke":
                self.pair_revoke(args[0])
            elif self.server is None:
                raise ValueError("Codex is not installed; choose Install in the menu")
            elif action == "new":
                with self.lock:
                    if self.turn_id:
                        raise ValueError("Stop the current turn before switching sessions")
                if self.target == "local":
                    path = Path(args[0]).expanduser().resolve(strict=True)
                    if not path.is_dir():
                        raise ValueError("Project must be a directory")
                else:
                    path = posixpath.normpath(args[0])
                    if not posixpath.isabs(path):
                        raise ValueError("Remote project path must be absolute")
                thread = self.server.start_thread(path)
                with self.lock:
                    self.thread_id = thread["id"]
                    self.save_session(thread["id"], str(path))
                self.emit("thread", thread["id"], str(path))
            elif action == "resume":
                with self.lock:
                    if self.turn_id:
                        raise ValueError("Stop the current turn before switching sessions")
                    if args[0] not in {s["id"] for s in self.sessions() if s.get("target", "local") == self.target}:
                        raise ValueError("Unknown session")
                thread = self.server.resume_thread(args[0])
                with self.lock:
                    self.thread_id = thread["id"]
                self.emit("thread", thread["id"], str(thread.get("cwd") or ""))
                lines = []
                for turn in thread.get("turns", []):
                    for item in turn.get("items", []):
                        if item.get("type") == "userMessage":
                            text = " ".join(x.get("text", "") for x in item.get("content", []) if x.get("type") == "text")
                            lines.append("You: " + text)
                        elif item.get("type") == "agentMessage":
                            lines.append("Codex: " + item.get("text", ""))
                self.emit("history", "\n".join(lines))
            elif action == "sessions":
                entries = [s for s in self.sessions() if s.get("target", "local") == self.target][:9]
                self.emit("sessions", *[s["id"] + "\n" + s["cwd"] for s in entries])
            elif action == "send":
                with self.lock:
                    if not self.thread_id or self.turn_id:
                        raise ValueError("Start a session first and wait for the current turn")
                    # Reserve the slot before the request to avoid duplicate sends.
                    self.turn_id = "starting"
                    thread_id = self.thread_id
                try:
                    turn = self.server.start_turn(thread_id, args[0])
                    with self.lock:
                        # A completion notification can race the request response.
                        if self.turn_id == "starting":
                            self.turn_id = turn["id"]
                            self.emit("turn", turn["id"])
                except Exception:
                    with self.lock:
                        self.turn_id = None
                    raise
            elif action == "interrupt":
                with self.lock:
                    thread_id, turn_id = self.thread_id, self.turn_id
                if not thread_id or not turn_id or turn_id == "starting":
                    raise ValueError("No active turn to interrupt")
                self.server.interrupt(thread_id, turn_id)
            elif action == "approve":
                if args[1] not in ("accept", "decline"):
                    raise ValueError("Invalid approval decision")
                with self.lock:
                    request_id, reviewable = self.pending[args[0]]
                    if args[1] == "accept" and not reviewable:
                        raise ValueError("Full approval details unavailable; deny this request")
                    self.pending.pop(args[0])
                self.server.respond(request_id, {"decision": args[1]})
            elif action == "login":
                result = self.server.request("account/login/start", {"type": "chatgptDeviceCode"})
                url = result.get("verificationUrl", "")
                parsed = urllib.parse.urlsplit(url)
                if parsed.scheme != "https" or parsed.netloc != "auth.openai.com" or parsed.path != "/codex/device" or parsed.query or parsed.fragment:
                    raise ValueError("Codex returned an unexpected sign-in address")
                self.emit("login", url, result.get("userCode", ""))
            else:
                raise ValueError("Unknown action")
        except (CodexError, ValueError, KeyError, OSError, IndexError, tarfile.TarError, subprocess.SubprocessError) as exc:
            self.emit("error", str(exc), action)

    def close(self):
        self.stop.set()
        if self.server:
            self.server.close()
        if self.event_thread and self.event_thread.is_alive():
            self.event_thread.join(timeout=2)


def main():
    output_lock = threading.Lock()

    def emit(kind, *fields):
        with output_lock:
            print("\t".join([kind] + [encode(field) for field in fields]), flush=True)

    bridge = Bridge(None, emit)
    try:
        bridge.server = AppServer((codex_executable(), "app-server"))
        bridge.start()
    except (OSError, CodexError) as exc:
        if bridge.server:
            bridge.server.close()
        bridge.server = None
        emit("error", f"Unable to start Codex: {exc}")
        emit("setup-required", "")
    try:
        for line in sys.stdin:
            try:
                parts = line.rstrip("\n").split("\t")
                action, args = parts[0], [decode(v) for v in parts[1:]]
            except (ValueError, UnicodeError) as exc:
                emit("error", f"Invalid client message: {exc}")
                continue
            if action == "quit":
                break
            threading.Thread(target=bridge.command, args=(action, args), daemon=True).start()
    finally:
        bridge.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
