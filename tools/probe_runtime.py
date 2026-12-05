#!/usr/bin/env python3
"""Measure app-server startup and authentication status without a model call."""
import argparse
import json
import select
import subprocess
import sys
import time


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("codex", help="path to the Codex executable")
    args = parser.parse_args()
    start = time.monotonic()
    proc = subprocess.Popen([args.codex, "app-server"], stdin=subprocess.PIPE,
                            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    try:
        def request(request_id, method, params):
            proc.stdin.write((json.dumps({"id": request_id, "method": method, "params": params}) + "\n").encode())
            proc.stdin.flush()
            deadline = time.monotonic() + 45
            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0 or not select.select([proc.stdout], [], [], remaining)[0]:
                    raise TimeoutError(method + " timed out")
                line = proc.stdout.readline()
                if not line:
                    raise RuntimeError("app-server exited")
                message = json.loads(line)
                if message.get("id") == request_id and "method" not in message:
                    if "error" in message:
                        raise RuntimeError(message["error"].get("message", "request failed"))
                    return message["result"]

        request(1, "initialize", {"clientInfo": {"name": "cardputer_zero_probe", "title": "CardputerZero probe", "version": "0.1.0"}})
        elapsed = time.monotonic() - start
        proc.stdin.write(b'{"method":"initialized"}\n')
        proc.stdin.flush()
        account = request(2, "account/read", {"refreshToken": False})
        print(f"app-server initialized in {elapsed:.2f}s")
        print("signed in:", bool(account.get("account")))
        if sys.platform.startswith("linux"):
            with open(f"/proc/{proc.pid}/status", encoding="utf-8") as status:
                for line in status:
                    if line.startswith(("VmRSS:", "VmHWM:")):
                        print(line.strip())
    finally:
        proc.stdin.close()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.terminate()
            proc.wait(timeout=5)
        proc.stdout.close()


if __name__ == "__main__":
    main()
