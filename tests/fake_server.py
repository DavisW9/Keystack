import json
import sys

for line in sys.stdin:
    message = json.loads(line)
    method = message.get("method")
    if method == "exit":
        break
    if method == "notification":
        print(json.dumps({"method": "item/agentMessage/delta", "params": {"delta": "hello"}}), flush=True)
    if "id" in message:
        if method == "fail":
            response = {"id": message["id"], "error": {"message": "expected failure"}}
        else:
            response = {"id": message["id"], "result": {"method": method, "params": message.get("params")}}
        print(json.dumps(response), flush=True)
