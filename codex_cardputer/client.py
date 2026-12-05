"""A small, transport-independent client for Codex's stdio app-server protocol."""

import itertools
import json
import queue
import subprocess
import threading


class CodexError(Exception):
    pass


class AppServer:
    def __init__(self, command=("codex", "app-server")):
        self.process = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                        stderr=subprocess.DEVNULL, text=True, bufsize=1)
        self.events = queue.Queue()
        self._pending = {}
        self._lock = threading.Lock()
        self._write_lock = threading.Lock()
        self._ids = itertools.count(1)
        self._closed = False
        self._disconnected = False
        self._reader = threading.Thread(target=self._read, daemon=True)
        self._reader.start()

    def _send(self, message):
        with self._write_lock:
            if self._closed or self.process.poll() is not None:
                raise CodexError("Codex app-server is not running")
            try:
                self.process.stdin.write(json.dumps(message, ensure_ascii=False) + "\n")
                self.process.stdin.flush()
            except (BrokenPipeError, OSError) as exc:
                raise CodexError("Could not send to Codex app-server") from exc

    def _read(self):
        try:
            for line in self.process.stdout:
                try:
                    message = json.loads(line)
                except json.JSONDecodeError:
                    self.events.put({"method": "client/error", "params": {"message": "Invalid server JSON"}})
                    continue
                if not isinstance(message, dict):
                    continue
                if "method" not in message and "id" in message:
                    with self._lock:
                        waiter = self._pending.get(message["id"])
                    if waiter:
                        waiter.put(message)
                else:
                    self.events.put(message)
        finally:
            with self._lock:
                self._disconnected = True
                pending = list(self._pending.values())
            for waiter in pending:
                waiter.put({"error": {"message": "Codex app-server exited"}})
            self.events.put({"method": "client/disconnected", "params": {}})

    def request(self, method, params=None, timeout=30):
        request_id = next(self._ids)
        waiter = queue.Queue()
        with self._lock:
            if self._disconnected:
                raise CodexError("Codex app-server exited")
            self._pending[request_id] = waiter
        try:
            self._send({"id": request_id, "method": method, "params": params or {}})
            try:
                response = waiter.get(timeout=timeout)
            except queue.Empty as exc:
                raise CodexError(f"Timed out waiting for {method}") from exc
            if "error" in response:
                raise CodexError(response["error"].get("message", "Codex request failed"))
            return response.get("result")
        finally:
            with self._lock:
                self._pending.pop(request_id, None)

    def initialize(self):
        result = self.request("initialize", {"clientInfo": {"name": "cardputer_zero", "title": "Codex for CardputerZero", "version": "0.1.0"}})
        self._send({"method": "initialized"})
        return result

    def start_thread(self, cwd):
        return self.request("thread/start", {"cwd": str(cwd)})["thread"]

    def resume_thread(self, thread_id):
        return self.request("thread/resume", {"threadId": thread_id})["thread"]

    def start_turn(self, thread_id, text):
        return self.request("turn/start", {"threadId": thread_id, "input": [{"type": "text", "text": text, "text_elements": []}]})["turn"]

    def interrupt(self, thread_id, turn_id):
        return self.request("turn/interrupt", {"threadId": thread_id, "turnId": turn_id})

    def respond(self, request_id, result):
        self._send({"id": request_id, "result": result})

    def reject_request(self, request_id, message="Unsupported request"):
        self._send({"id": request_id, "error": {"code": -32601, "message": message}})

    def close(self):
        with self._write_lock:
            if self._closed:
                return
            self._closed = True
            if self.process.stdin:
                self.process.stdin.close()
        try:
            self.process.wait(timeout=3)
        except subprocess.TimeoutExpired:
            self.process.terminate()
            try:
                self.process.wait(timeout=3)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait()
        self._reader.join(timeout=3)
        if self.process.stdout:
            self.process.stdout.close()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()
