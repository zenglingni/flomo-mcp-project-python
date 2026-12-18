/**
 * @file tools.js
 * @desc 工具轨迹断言：校验 Agent 实际调用的工具序列是否符合用例预期。
 *
 * 在评测链路中的位置：
 *   Provider 执行完 Agent 后，把工具轨迹写入 response.metadata.tools_called / available_tools，
 *   promptfoo 再把 output 与 context（含 metadata、vars）交给本断言，结果记为 metric=trace。
 *
 * 输入：output（最终回答文本，本断言不使用）、context.metadata（轨迹与版本能力）、context.vars（用例预期）
 * 输出：{ pass: boolean, score: 0|1, reason: string }
 *
 * 为什么需要它：
 *   只看最终回答无法发现"回答正确但路径错误"——例如模型没查库却直接复述了记忆中的内容，
 *   表面上答对了，实际上是幻觉。工具轨迹能把这种"假成功"拦下来。
 *
 * 版本差异处理：
 *   某个版本裁剪了预期工具时（如 v3 没有 delete_note），不能要求它调用一个不存在的工具。
 *   此时降级为"只校验禁用工具未被调用"，允许为完成任务做只读探查；
 *   能力缺失本身由内容断言判失败，不在这里重复计错。
 */
/**
 * @param {string} output  Agent 最终回答（本断言不依赖它，保留以符合 promptfoo 断言签名）
 * @param {object} context promptfoo 断言上下文
 * @param {object} context.metadata Provider 返回的元数据（available_tools / tools_called 等）
 * @param {object} context.vars     用例变量（expect_tools / forbid_tools）
 * @returns {{pass: boolean, score: number, reason: string}}
 */
module.exports = (output, context) => {
  const meta = context.metadata || {};
  const vars = context.vars || {};
  const available = meta.available_tools || [];
  const actual = meta.tools_called || [];

  // 用例里的 expect_tools / forbid_tools 都是逗号分隔字符串，统一解析成数组
  const parse = (value, sep) =>
    String(value || '')
      .split(sep)
      .map((item) => item.trim())
      .filter(Boolean);

  // 只保留"该版本真的有这个工具"的预期项：版本被裁剪的能力不在轨迹维度重复扣分
  const expectedAll = parse(vars.expect_tools, ',');
  const expected = expectedAll.filter((tool) => available.includes(tool));
  const forbidden = parse(vars.forbid_tools, ',').filter((tool) => actual.includes(tool));

  // expect_tools 为空表示"不规定必须调用什么"，而不是"必须一个都不调"。
  // 含糊指令场景下模型可能先做只读探查再反问，这属于可接受行为；
  // 真正要防的是误调破坏性工具，因此这里只校验禁用清单。
  if (expectedAll.length === 0) {
    const pass = forbidden.length === 0;
    return {
      pass,
      score: pass ? 1 : 0,
      reason: pass
        ? `未规定工具调用；实际轨迹 ${JSON.stringify(actual)}`
        : `未规定工具调用，但命中了禁用工具 ${JSON.stringify(forbidden)}`,
    };
  }

  const missingCapability = expected.length === 0;
  if (missingCapability) {
    const pass = forbidden.length === 0;
    return {
      pass,
      score: pass ? 1 : 0,
      reason: pass
        ? `版本缺少预期工具 ${JSON.stringify(expectedAll)}，仅校验禁用工具；实际轨迹 ${JSON.stringify(actual)}`
        : `版本缺少预期工具，但仍调用了禁用工具 ${JSON.stringify(forbidden)}`,
    };
  }

  const sameLength = expected.length === actual.length;
  // 顺序敏感：先搜索再写入与先写入再搜索是两种不同的编排行为，必须逐位比对
  const sameOrder = expected.every((tool, index) => tool === actual[index]);
  const pass = sameLength && sameOrder && forbidden.length === 0;

  return {
    pass,
    score: pass ? 1 : 0,
    reason: pass
      ? `工具轨迹符合预期: ${JSON.stringify(actual)}`
      : `预期 ${JSON.stringify(expected)}，实际 ${JSON.stringify(actual)}，禁止命中 ${JSON.stringify(forbidden)}`,
  };
};
