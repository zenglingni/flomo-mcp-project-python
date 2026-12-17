"""Streamable HTTP 协议测试场景定义（元数据部分）。

为什么把"场景元数据"与"执行逻辑"分开
------------------------------------
执行逻辑要起服务端、发真实请求，写在一个文件里会既长又难定位；
而报告、用例完整性断言、指标分类只需要元数据。
因此这里只声明"有哪些场景、验证什么、期望什么"，执行函数集中在 `runner.py`，
两边通过 `scenario_id` 关联，并用启动断言保证没有漏实现或多实现。

六类场景与需求的对应关系
------------------------
1. connection  —— 连接建立与断开
2. streaming   —— 流式数据传输完整性
3. multiplex   —— 多路复用能力
4. error       —— 异常场景处理（含边界）
5. retry       —— 超时与重试机制（含异常注入）
6. performance —— 并发请求性能指标
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, List


@dataclass(frozen=True)
class Scenario:
    """一个测试场景的静态描述。

    :param scenario_id: 全局唯一 ID，报告与失败定位都靠它
    :param category:    所属类别，决定由哪个指标负责判定
    :param title:       一行标题，进入报告表格
    :param purpose:     测试目的（为什么需要这条用例）
    :param verify:      验证点（具体断言什么）
    :param boundary:    是否属于边界/异常注入类用例（报告中单独标注）
    """

    scenario_id: str
    category: str
    title: str
    purpose: str
    verify: str
    boundary: bool = False


SCENARIOS: List[Scenario] = [
    # ------------------------------------------------------------------
    # A. 连接建立与断开
    # ------------------------------------------------------------------
    Scenario(
        "CONN-01",
        "connection",
        "握手与会话下发",
        "确认 initialize 能建立会话并拿到唯一 session id，后续请求凭它路由",
        "状态为 CONNECTED、session id 非空、tools/list 可用",
    ),
    Scenario(
        "CONN-02",
        "connection",
        "显式关闭与失效校验",
        "DELETE 必须真正销毁服务端会话，关闭后再次调用应被判定为会话不存在",
        "DELETE 返回 204、客户端状态 CLOSED、旧会话再调用返回 404",
    ),
    Scenario(
        "CONN-03",
        "connection",
        "未握手直接调用",
        "客户端在 NEW 状态调用属于编程错误，必须在本地就拒绝，避免发出必然 404 的请求",
        "抛 RuntimeError 且不产生任何网络请求",
        boundary=True,
    ),
    Scenario(
        "CONN-04",
        "connection",
        "重复 close 幂等",
        "关闭流程可能被 finally 与显式调用各触发一次，重复关闭不能抛错或泄漏连接",
        "两次 close 均不抛异常、状态保持 CLOSED",
        boundary=True,
    ),
    # ------------------------------------------------------------------
    # B. 流式数据传输完整性
    # ------------------------------------------------------------------
    Scenario(
        "STREAM-01",
        "streaming",
        "进度流完整性与事件连续性",
        "流式方法必须逐块推送进度并以同一 request id 收尾，事件 id 用于断线续传，不能有空洞",
        "进度块数 == steps、事件 id 严格连续递增、最终结果 steps 与进度一致",
    ),
    Scenario(
        "STREAM-02",
        "streaming",
        "进度块数上限",
        "steps 允许的最大值必须能正常完成，验证长流不会因事件缓冲或超时被截断",
        "50 块全部到达且最终结果正确",
        boundary=True,
    ),
    Scenario(
        "STREAM-03",
        "streaming",
        "进度参数越界拒绝",
        "steps 为 0 或超出上限时必须提前返回参数错误，而不是开始流式响应后再中断",
        "两次调用均返回 -32602 且响应为 JSON（非 SSE）",
        boundary=True,
    ),
    # ------------------------------------------------------------------
    # C. 多路复用
    # ------------------------------------------------------------------
    Scenario(
        "MUX-01",
        "multiplex",
        "独立会话并发隔离",
        "每个客户端应拥有独立会话，并发时服务端不能把 A 的响应写到 B 的流里",
        "5 路并发 session id 互不相同，各自结果与输入一一对应，零错误",
    ),
    Scenario(
        "MUX-02",
        "multiplex",
        "单会话并发请求复用",
        "同一会话内并发请求必须靠 request id 区分响应，验证客户端 id 分配与匹配无竞态",
        "5 路并发结果全部正确、请求 id 互不重复、零错误",
    ),
    # ------------------------------------------------------------------
    # D. 异常场景处理
    # ------------------------------------------------------------------
    Scenario(
        "ERR-01",
        "error",
        "非法 JSON 报文",
        "报文解析失败属于协议层错误，必须返回 -32700 而不是 500，便于客户端区分重试策略",
        "HTTP 400 且 JSON-RPC 错误码为 -32700",
        boundary=True,
    ),
    Scenario(
        "ERR-02",
        "error",
        "未知方法",
        "未实现的方法必须返回 -32601，客户端据此判断不可重试",
        "错误码 -32601",
        boundary=True,
    ),
    Scenario(
        "ERR-03",
        "error",
        "未知工具",
        "工具名写错属于调用方式错误，必须返回 -32602 而不是工具级 isError",
        "错误码 -32602",
        boundary=True,
    ),
    Scenario(
        "ERR-04",
        "error",
        "缺少工具名",
        "tools/call 缺 name 时应直接判参数非法，而不是落到注册表里抛内部错误",
        "错误码 -32602",
        boundary=True,
    ),
    Scenario(
        "ERR-05",
        "error",
        "Accept 头不合法",
        "客户端必须声明可接受 JSON 或 SSE，否则服务端无法决定响应形态，应返回 406",
        "HTTP 406",
        boundary=True,
    ),
    Scenario(
        "ERR-06",
        "error",
        "批量请求语义",
        "批量里混入流式方法无法用单一 Content-Type 表达，必须拒绝该条；空批量属于非法请求",
        "正常批量 2 条响应、流式条目 -32600、空批量 HTTP 400",
        boundary=True,
    ),
    Scenario(
        "ERR-07",
        "error",
        "GET 推送流的会话校验",
        "订阅推送必须绑定有效会话：缺会话 400、会话失效 404，避免匿名订阅",
        "无会话 400、伪造会话 404",
        boundary=True,
    ),
    Scenario(
        "ERR-08",
        "error",
        "非法 Last-Event-ID 容错",
        "断点续传头被污染时不应拒绝连接：按「无断点」处理并照常建流，属于可恢复瑕疵",
        "GET 建流成功（200）、不回放历史事件",
        boundary=True,
    ),
    Scenario(
        "ERR-09",
        "error",
        "SSE 流提前中断",
        "服务端在给出结果前断开时，客户端必须报传输错误而不是把半截响应当成功",
        "抛 TransportError，且不得返回部分结果",
        boundary=True,
    ),
    # ------------------------------------------------------------------
    # E. 超时与重试
    # ------------------------------------------------------------------
    Scenario(
        "RETRY-01",
        "retry",
        "连接不可达重试耗尽",
        "网络层瞬断应重试，但必须有上限，避免雪崩式无限重试",
        "重试次数 == max_retries、抛 TransportError、状态回到 NEW",
        boundary=True,
    ),
    Scenario(
        "RETRY-02",
        "retry",
        "会话失效自动重登",
        "服务端会话过期返回 404 时，客户端应重新握手并只重放一次请求，而不是把 404 当业务错误",
        "会话 id 已更换、请求最终成功、重放次数为 1",
    ),
    Scenario(
        "RETRY-03",
        "retry",
        "5xx 退避后恢复",
        "服务端短暂 5xx 时应按指数退避重试并最终成功，验证退避间隔递增",
        "首次 503 后重试成功、重试 1 次、退避间隔递增",
        boundary=True,
    ),
    Scenario(
        "RETRY-04",
        "retry",
        "4xx 不重试",
        "客户端错误（400/406）重试只会重复失败，必须直接抛出并保留错误码",
        "抛 JsonRpcError、重试次数为 0",
        boundary=True,
    ),
    # ------------------------------------------------------------------
    # F. 并发性能
    # ------------------------------------------------------------------
    Scenario(
        "PERF-01",
        "performance",
        "10 路并发吞吐与延迟",
        "在并发压力下采集吞吐量与延迟分布，确认无错误且单请求延迟可控",
        "错误数为 0、吞吐 >= 5 req/s、最长单请求 <= 3000ms",
    ),
]


CATEGORIES: Dict[str, str] = {
    "connection": "连接建立与断开",
    "streaming": "流式数据传输完整性",
    "multiplex": "多路复用能力",
    "error": "异常场景处理",
    "retry": "超时与重试机制",
    "performance": "并发请求性能",
}


def scenario_by_id(scenario_id: str) -> Scenario:
    """按 ID 取场景，找不到直接抛错（防止执行器与元数据漂移）。"""
    for scenario in SCENARIOS:
        if scenario.scenario_id == scenario_id:
            return scenario
    raise KeyError(f"未定义的场景 ID: {scenario_id}")


def scenario_ids() -> set[str]:
    """全部场景 ID，供启动时与执行器注册表做一致性校验。"""
    return {scenario.scenario_id for scenario in SCENARIOS}
