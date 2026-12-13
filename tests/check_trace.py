"""
@file check_trace.py
@desc L4 层：MCP 协议 Trace 状态机校验器。
"""
import json
import sys
import argparse

def validate_trace(file_path: str) -> bool:
    try:
        with open(file_path, 'r', encoding='utf-8') as f:
            lines = f.readlines()
    except FileNotFoundError:
        return False

    state = "INIT"
    pending_ids = set()
    seen_ids = set()
    errors = []

    for line in lines:
        if not line.strip(): continue
        rec = json.loads(line)
        payload = rec["payload"]
        direction = rec["direction"]

        method = payload.get("method")
        msg_id = payload.get("id")

        if direction == "client->server" and method == "initialize":
            if state != "INIT": errors.append("时序错误：重复 initialize")
            if msg_id is not None:
                seen_ids.add(msg_id)
                pending_ids.add(msg_id)
            state = "WAIT_INIT_RESP"

        elif direction == "server->client" and state == "WAIT_INIT_RESP":
            if msg_id in pending_ids:
                pending_ids.remove(msg_id)
                state = "WAIT_INITIALIZED_NOTIFY"

        elif direction == "client->server" and method == "notifications/initialized":
            if msg_id is not None: errors.append("通知报文禁止携带 id")
            state = "READY"

        elif state == "READY":
            if direction == "client->server" and msg_id is not None:
                if msg_id in seen_ids: errors.append(f"重复请求 ID: {msg_id}")
                seen_ids.add(msg_id)
                pending_ids.add(msg_id)
            elif direction == "server->client" and msg_id is not None:
                if msg_id in pending_ids:
                    pending_ids.remove(msg_id)
                else:
                    errors.append(f"未发起的响应 ID: {msg_id}")

    if pending_ids: errors.append(f"丢包：{pending_ids}")
    if state != "READY": errors.append(f"握手未完成，最终状态：{state}")

    if not errors:
        return True
    print("❌ 协议校验失败：")
    for e in errors: print(f"  - {e}")
    return False

if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("file", help="trace.jsonl 路径")
    args = parser.parse_args()
    if validate_trace(args.file):
        print("✅ **PASS：协议校验全部通过**")
        sys.exit(0)
    else:
        sys.exit(1)
