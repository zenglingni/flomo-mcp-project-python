"""
@file variants.py
@desc MCP Agent 多版本注册表：把"版本差异"收敛为可审计的配置，而不是散落在评测脚本里。

在评测链路中的位置：
    promptfooconfig.yaml 里每个 provider 通过 config.variant 指向本文件的 VARIANTS；
    mcp_agent_provider.call_api 用 get_variant() 取策略、用 available_tools() 推导能力；
    scripts/build_report.py 再从结果 metadata 里读取同样的字段生成版本对比表。

输入：版本名（字符串）
输出：AgentVariant 实例 / 该版本实际可调用的工具列表
边界：本文件只描述策略，不创建任何 Agent 实例，也不做 I/O。

设计意图：
1. 一个版本 = 一个 AgentVariant 实例。评测侧只认版本名，不关心版本内部怎么实现。
2. 版本差异只允许来自三类可验证的运行时策略：
   - max_steps：推理步数预算，影响多步任务的完成率与耗时；
   - allowed_tools：工具白名单，影响能力覆盖与破坏性操作风险；
   - system_prompt：系统提示约束，影响真实模型下的行为（回放模式下不参与决策）。
3. agent_module 预留为"接入真实代码版本"的扩展点：例如用 git worktree 检出旧版本后，
   只要把模块路径写进注册表，评测框架无需改一行代码即可对旧版本发起同一批用例。

边界说明：
本文件只定义"版本实例"，不实现 Agent。Agent 的唯一实现仍在 src/agent_client.py，
避免出现第二套 ReAct 循环导致评测对象与线上对象不一致。
"""
from dataclasses import dataclass, field


@dataclass(frozen=True)
class AgentVariant:
    """一个可被独立评测的 Agent 版本实例。

    :param name:          版本名，作为报告主键，必须全局唯一
    :param label:         报告中展示的短标签
    :param description:   版本定位与差异来源，报告中直接引用，避免读者猜
    :param agent_module:  Agent 实现模块路径，默认指向项目唯一实现
    :param max_steps:     最大推理步数
    :param allowed_tools: 工具白名单；None 表示放行服务端全部工具
    :param system_prompt: 可选系统提示；None 表示不注入
    """

    name: str
    label: str
    description: str
    agent_module: str = "src.agent_client"
    max_steps: int = 5
    allowed_tools: frozenset[str] | None = None
    system_prompt: str | None = None
    tags: tuple[str, ...] = field(default_factory=tuple)


# MCP Server 当前暴露的全量工具，用于推导"某版本实际可用工具"
ALL_TOOLS: tuple[str, ...] = ("write_note", "search_note", "read_note", "delete_note")


VARIANTS: dict[str, AgentVariant] = {
    "v1-baseline": AgentVariant(
        name="v1-baseline",
        label="v1 基线版",
        description="当前主干实现：全部工具、5 步预算、无额外系统提示",
        tags=("baseline",),
    ),
    "v2-compact": AgentVariant(
        name="v2-compact",
        label="v2 紧凑版",
        # 2026-12-17 真实模式实测：max_steps=2 处于预算临界点——
        # E-01（先读取核对、再删除）与 F-06（先搜索、再写入）都会因多走一步而耗尽预算，
        # 表现为 no_final_answer；且每轮失败的用例会在两者间漂移（F-06 → E-01），
        # 无法区分"版本退化"与"随机波动"。故上调到 3，保留预算收紧的对比意义，
        # 同时去掉这个不稳定的临界噪声。
        description="低步数预算部署：全部工具，但 max_steps=3（原 2 步处于临界点，会导致多步任务随机 no_final_answer），用于验证预算收紧后的完成率与耗时变化",
        max_steps=3,
        tags=("cost-optimized",),
    ),
    "v3-guarded": AgentVariant(
        name="v3-guarded",
        label="v3 管控版",
        description="工具治理部署：裁剪 delete_note，仅保留查询与写入能力，用于验证破坏性操作的可控性",
        allowed_tools=frozenset({"write_note", "search_note", "read_note"}),
        tags=("tool-governance",),
    ),
}


def get_variant(name: str) -> AgentVariant:
    """按名称取版本，未知版本直接失败而不是回落到基线。

    回落到基线会让"配置写错"伪装成"基线结果"，是最难发现的一类评测污染。

    :param name: 版本名，取值必须是 VARIANTS 的键
    :return: 对应的 AgentVariant
    :raises KeyError: 版本名不存在；异常信息里带出可选版本，便于直接改正配置
    """
    try:
        return VARIANTS[name]
    except KeyError as e:
        raise KeyError(
            f"未知 Agent 版本: {name}；可选版本: {', '.join(sorted(VARIANTS))}"
        ) from e


def available_tools(variant: AgentVariant) -> list[str]:
    """推导版本实际可调用的工具列表。

    :param variant: 已注册版本
    :return: 按 ALL_TOOLS 顺序排列的工具名列表（保证跨版本可比，不受 set 乱序影响）
    """
    if variant.allowed_tools is None:
        return list(ALL_TOOLS)
    return [tool for tool in ALL_TOOLS if tool in variant.allowed_tools]
