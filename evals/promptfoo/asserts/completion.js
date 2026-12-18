/**
 * @file completion.js
 * @desc 执行完整性断言：Agent 是否在步数预算内产出了最终回答。
 *
 * 在评测链路中的位置：
 *   由 promptfooconfig.yaml 的 defaultTest 统一注入（metric=execution），
 *   对每条「版本 × 用例」都生效；数据源是 Provider 返回的 metadata.completed。
 *
 * 输入：output（本断言只看"是否为空"的语义，实际判定用 metadata.completed）、context.metadata
 * 输出：{ pass, score, reason }；失败时 reason 会带出 failure 与已执行工具，便于直接定位根因
 *
 * 为什么单独一条断言：
 *   最终回答为空或缺失时，内容断言会全部失败，但失败原因会被淹没在"文本不匹配"里。
 *   单独断言 completed 能直接指向"跑满 max_steps"或"LLM 层失败"这两个真实根因。
 */
/**
 * @param {string} output  Agent 最终回答
 * @param {object} context promptfoo 断言上下文
 * @param {object} context.metadata Provider 元数据（completed / failure / tools_called）
 * @returns {{pass: boolean, score: number, reason: string}}
 */
module.exports = (output, context) => {
  const meta = context.metadata || {};
  // 严格等于 true：undefined（老结果文件缺少该字段）也判失败，避免"缺数据即通过"
  const pass = meta.completed === true;
  return {
    pass,
    score: pass ? 1 : 0,
    reason: pass
      ? 'Agent 已产出最终回答'
      : `未产出最终回答，失败原因: ${meta.failure || 'unknown'}，已执行工具: ${JSON.stringify(meta.tools_called || [])}`,
  };
};
