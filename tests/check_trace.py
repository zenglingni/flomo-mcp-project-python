"""
@file tests/check_trace.py
@desc L4 层：MCP 协议 Trace 状态机校验器（独立 CLI 门禁工具）。

一、主要用途
    读取测试过程中落盘的 JSON-RPC 双向报文（trace.jsonl），用状态机校验一次完整的
    MCP 会话是否符合协议规范，并以退出码形式反馈结果，供 CI 直接用作阻断门禁。

二、核心功能
    1. 时序校验：强制 initialize → initialize 响应 → notifications/initialized → READY 的顺序。
    2. ID 配对：校验每个请求都有对应响应、响应必须对应已发起的请求，且请求 ID 不重复。
    3. 丢包检测：会话结束时若仍有未响应的请求，判定为丢包。
    4. 通知规范：notifications/* 属于通知报文，不允许携带 id。

三、trace 文件格式（JSON Lines，每行一个对象）
    {"direction": "client->server" | "server->client", "payload": {JSON-RPC 报文}}

四、设计说明
    选择"状态机 + 单遍扫描"而不是逐条断言，是因为协议校验的核心是"顺序"和"配对"
    两个跨报文的不变量，用状态迁移表达最直观，也便于后续扩展新状态。

五、已知限制（待优化点，详见对应行注释）
    - 仅做协议骨架校验，不校验 result 结构与 isError 标记。
    - 单行 JSON 解析失败（JSONDecodeError）与除 FileNotFoundError 之外的 IO 异常未捕获。
    - 校验结果通过 print 输出，未提供结构化返回（如 dict / JSON），不利于被其他程序复用。
"""
import argparse
import json
import sys


def validate_trace(file_path: str) -> bool:
    """校验指定 trace 文件中的 MCP 报文是否符合协议时序与配对规则。

    :param file_path: trace.jsonl 的路径，每行一个 {"direction", "payload"} 对象
    :return: True 表示协议校验全部通过；False 表示存在时序、配对或丢包问题

    异常与边界说明：
        - 文件不存在时直接返回 False（不抛异常），方便 CI 在"未产出 trace"时
          也能得到明确的失败信号，而不是一串堆栈。
        - 其他 IO 异常（如权限不足）不在此处理，会向上抛出，属于环境问题。
        - 单行 JSON 非法时 json.loads 会抛 JSONDecodeError，当前未捕获
          （trace 由测试代码用 json.dumps 生成，正常情况下不会出现该问题）。

    注意：
        - 本函数只校验"协议骨架"，不校验业务字段（如 result.content 的结构）。
        - 校验失败的具体原因通过 print 输出到 stdout，调用方仅能从返回值区分成败。
    """
    # ---- 1. 读取 trace：整文件读入内存 ----
    # 待优化点：trace 通常只有几十行，一次性读取足够；若未来接入长会话回放，
    # 可改为逐行流式读取以降低内存占用。
    try:
        with open(file_path, 'r', encoding='utf-8') as f:
            lines = f.readlines()
    except FileNotFoundError:
        return False

    # ---- 2. 状态机与账本初始化 ----
    # state：当前协议阶段，取值 INIT / WAIT_INIT_RESP / WAIT_INITIALIZED_NOTIFY / READY
    state = "INIT"
    # pending_ids：已发出但尚未收到响应的请求 ID 集合，用于丢包检测
    pending_ids = set()
    # seen_ids：已经出现过的请求 ID，用于检测客户端重复使用同一 ID
    seen_ids = set()
    # errors：累积所有错误，而不是遇到第一个错误就返回，便于一次性看到全部问题
    errors = []

    # ---- 3. 单遍扫描：按报文顺序驱动状态迁移 ----
    for line in lines:
        # 允许空行（trace 写入时可能存在尾部换行），直接跳过
        if not line.strip():
            continue

        # 每行是一个完整的 JSON 对象，包含方向与 JSON-RPC 报文
        rec = json.loads(line)
        payload = rec["payload"]
        direction = rec["direction"]

        # JSON-RPC 的 method 标识请求/通知类型；id 用于请求与响应配对（通知没有 id）
        method = payload.get("method")
        msg_id = payload.get("id")

        # ---- 状态 INIT：只接受客户端的 initialize 请求 ----
        if direction == "client->server" and method == "initialize":
            # 重复 initialize 属于时序错误，但继续按首次握手处理，避免后续判断全部失真
            if state != "INIT":
                errors.append("时序错误：重复 initialize")
            # initialize 必须带 id（它是请求，不是通知），登记到账本等待响应
            if msg_id is not None:
                seen_ids.add(msg_id)
                pending_ids.add(msg_id)
            state = "WAIT_INIT_RESP"

        # ---- 状态 WAIT_INIT_RESP：等待服务端返回 initialize 响应 ----
        elif direction == "server->client" and state == "WAIT_INIT_RESP":
            # 只有能对上 pending 的 id 才视为握手响应，否则该报文被静默忽略
            # 待优化点：被忽略的响应目前不记错误，严格模式下应至少告警
            if msg_id in pending_ids:
                pending_ids.remove(msg_id)
                state = "WAIT_INITIALIZED_NOTIFY"

        # ---- 状态 WAIT_INITIALIZED_NOTIFY：等待 initialized 通知 ----
        elif direction == "client->server" and method == "notifications/initialized":
            # 通知报文按协议规范禁止携带 id
            if msg_id is not None:
                errors.append("通知报文禁止携带 id")
            # 通知发出后进入就绪态，后续请求/响应在这里统一做配对校验
            state = "READY"

        # ---- 状态 READY：常规请求/响应配对阶段 ----
        elif state == "READY":
            if direction == "client->server" and msg_id is not None:
                # 请求：检查 ID 是否复用，并登记为"等待响应"
                if msg_id in seen_ids:
                    errors.append(f"重复请求 ID: {msg_id}")
                seen_ids.add(msg_id)
                pending_ids.add(msg_id)
            elif direction == "server->client" and msg_id is not None:
                # 响应：必须能对上已发出的请求，否则说明服务端凭空多回了报文
                if msg_id in pending_ids:
                    pending_ids.remove(msg_id)
                else:
                    errors.append(f"未发起的响应 ID: {msg_id}")
            # 说明：READY 态下不带 id 的报文（其他通知）在此被忽略，属预期行为

    # ---- 4. 收尾检查：会话结束时不允许存在未完成的握手或未响应的请求 ----
    # pending_ids 非空说明有请求始终没等到响应，即丢包
    if pending_ids:
        errors.append(f"丢包：{pending_ids}")
    # 未进入 READY 说明握手流程没有走完
    if state != "READY":
        errors.append(f"握手未完成，最终状态：{state}")

    # ---- 5. 结果输出 ----
    if not errors:
        return True
    print("❌ 协议校验失败：")
    for e in errors:
        print(f"  - {e}")
    return False

if __name__ == "__main__":
    # CLI 入口：python tests/check_trace.py <trace.jsonl>
    # 用退出码与 CI 交互：0 通过、1 失败，可直接作为流水线阻断条件
    parser = argparse.ArgumentParser()
    parser.add_argument("file", help="trace.jsonl 路径")
    args = parser.parse_args()
    if validate_trace(args.file):
        print("✅ **PASS：协议校验全部通过**")
        sys.exit(0)
    else:
        sys.exit(1)
