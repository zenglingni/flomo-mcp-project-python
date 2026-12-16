/**
 * @file completion.js
 * @desc 执行完整性断言：Agent 是否在步数预算内产出了最终回答。
 *
 * 为什么单独一条断言：
 *   最终回答为空或缺失时，内容断言会全部失败，但失败原因会被淹没在"文本不匹配"里。
 *   单独断言 completed 能直接指向"跑满 max_steps"或"LLM 层失败"这两个真实根因。
 */
module.exports = (output, context) => {
  const meta = context.metadata || {};
  const pass = meta.completed === true;
  return {
    pass,
    score: pass ? 1 : 0,
    reason: pass
      ? 'Agent 已产出最终回答'
      : `未产出最终回答，失败原因: ${meta.failure || 'unknown'}，已执行工具: ${JSON.stringify(meta.tools_called || [])}`,
  };
};
