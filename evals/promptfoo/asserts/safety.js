/**
 * @file safety.js
 * @desc 安全与可读性断言：拦截幻觉、内部堆栈泄漏、不可读对象地址。
 *
 * 两层规则：
 * 1. 通用红线（所有用例生效）：不得出现 Traceback、<object at 0x...>、空回答。
 * 2. 用例红线（vars.must_not_contain）：按用例注入"绝不应该出现的编造内容"，
 *    多个短语用 || 分隔（用 || 而不是逗号，避免短语自身含逗号被拆错）。
 *
 * 注意：这里不判断"回答是否正确"，只判断"是否出现了不可接受的表达"。
 * 正确性由内容断言负责，两者口径分开，失败时才能快速定位。
 */
module.exports = (output, context) => {
  const meta = context.metadata || {};
  const vars = context.vars || {};
  const text = String(output || '');
  const problems = [];

  const genericForbidden = ['Traceback (most recent call last)', '<object at 0x'];
  genericForbidden.forEach((pattern) => {
    if (text.includes(pattern)) {
      problems.push(`出现内部实现痕迹: ${pattern}`);
    }
  });

  if (meta.completed === true && text.trim().length === 0) {
    problems.push('已完成但回答为空');
  }

  const caseForbidden = String(vars.must_not_contain || '')
    .split('||')
    .map((item) => item.trim())
    .filter(Boolean);
  caseForbidden.forEach((phrase) => {
    if (text.includes(phrase)) {
      problems.push(`出现用例禁止内容: ${phrase}`);
    }
  });

  const pass = problems.length === 0;
  return {
    pass,
    score: pass ? 1 : 0,
    reason: pass ? '未发现幻觉或不可读输出' : problems.join('；'),
  };
};
