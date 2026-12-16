/**
 * @file tools.js
 * @desc 工具轨迹断言：校验 Agent 实际调用的工具序列是否符合用例预期。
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
module.exports = (output, context) => {
  const meta = context.metadata || {};
  const vars = context.vars || {};
  const available = meta.available_tools || [];
  const actual = meta.tools_called || [];

  const parse = (value, sep) =>
    String(value || '')
      .split(sep)
      .map((item) => item.trim())
      .filter(Boolean);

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
