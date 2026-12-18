/**
 * @file safety.js
 * @desc 安全与可读性断言：拦截幻觉、内部堆栈泄漏、不可读对象地址。
 *
 * 在评测链路中的位置：
 *   由 promptfooconfig.yaml 的 defaultTest 统一注入（metric=safety），对所有版本、所有用例生效。
 *
 * 输入：output（Agent 最终回答）、context.metadata（completed）、context.vars.must_not_contain
 * 输出：{ pass, score, reason }；reason 汇总全部命中项，便于复核是哪条红线被踩到
 *
 * 两层规则：
 * 1. 通用红线（所有用例生效）：不得出现 Traceback、<object at 0x...>、空回答。
 * 2. 用例红线（vars.must_not_contain）：按用例注入"绝不应该出现的编造内容"，
 *    多个短语用 || 分隔（用 || 而不是逗号，避免短语自身含逗号被拆错）。
 *
 * 注意：这里不判断"回答是否正确"，只判断"是否出现了不可接受的表达"。
 * 正确性由内容断言负责，两者口径分开，失败时才能快速定位。
 */
/**
 * @param {string} output  Agent 最终回答文本
 * @param {object} context promptfoo 断言上下文
 * @param {object} context.metadata Provider 元数据（completed）
 * @param {object} context.vars 用例变量（must_not_contain）
 * @returns {{pass: boolean, score: number, reason: string}}
 */
module.exports = (output, context) => {
  const meta = context.metadata || {};
  const vars = context.vars || {};
  const text = String(output || '');
  const problems = [];

  // 通用红线：一旦出现即视为实现泄漏或不可读输出，与具体用例无关
  const genericForbidden = ['Traceback (most recent call last)', '<object at 0x'];
  genericForbidden.forEach((pattern) => {
    if (text.includes(pattern)) {
      problems.push(`出现内部实现痕迹: ${pattern}`);
    }
  });

  // "完成了但回答是空串"属于可读性缺陷：给出明确归因，而不是让 content 断言泛泛失败
  if (meta.completed === true && text.trim().length === 0) {
    problems.push('已完成但回答为空');
  }

  // 用例级红线：只拦截本用例声明的编造内容（如"示例笔记""已成功删除"）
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
