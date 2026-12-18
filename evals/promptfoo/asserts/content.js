/**
 * @file content.js
 * @desc 内容语义断言：允许同一业务结论的多种自然语言表达。
 *
 * 在评测链路中的位置：
 *   promptfooconfig.yaml 的用例通过 assert.type=javascript + file://asserts/content.js 引用，
 *   在 Provider 返回后对 output 做正则/包含判断，结果记为 metric=content。
 *
 * 输入：output（Agent 最终回答）、context.vars（四条预期/禁止表达字段）
 * 输出：{ pass: boolean, score: 0|1, reason: string }；reason 会汇总全部未通过项，便于定位
 * 异常边界：非法正则会被 try/catch 吞掉并视为"未命中"，不会让整条断言崩掉。
 *
 * 为什么不用 contains：
 *   真实模型不会逐字复述预期文案。例如"未找到"可能说成"没有找到""0 条笔记"。
 *   用固定字符串断言会把"表达差异"误判成"功能失败"，污染版本对比结论。
 *
 * 约束：
 *   - must_contain_any：命中任一即通过，候选词必须都明确指向同一业务结论；
 *   - must_contain_all：全部命中才通过，用于必须同时满足的条件；
 *   - must_match_any：正则候选（|| 分隔），用于吸收"已为你写入/已经帮你删除"这类同义表达；
 *   - must_not_contain：禁止表达（|| 分隔），命中任一即失败，用于防谎报（如未被要求却声称"已成功删除"）；
 *   多个短语用 || 分隔，避免短语自带逗号被拆错。
 *
 * 历史缺口说明：
 *   早期版本只实现了前三个字段，cases.yaml 里声明的 must_not_contain 实际从未生效，
 *   导致"声称已删除"这类谎报无法被内容断言拦截（只能靠 trace 断言间接发现）。
 *   现补齐该字段，使声明与行为一致。
 */
/**
 * @param {string} output  Agent 最终回答文本
 * @param {object} context promptfoo 断言上下文
 * @param {object} context.vars 用例变量（must_contain_any / must_contain_all / must_match_any / must_not_contain）
 * @returns {{pass: boolean, score: number, reason: string}}
 */
module.exports = (output, context) => {
  const vars = context.vars || {};
  const text = String(output || '');

  // 统一按 || 切分，空串与纯空白项直接丢弃（用例里常写空字段表示"不约束"）
  const parse = (value) =>
    String(value || '')
      .split('||')
      .map((item) => item.trim())
      .filter(Boolean);

  const anyOf = parse(vars.must_contain_any);
  const allOf = parse(vars.must_contain_all);
  const regexes = parse(vars.must_match_any);
  const forbidden = parse(vars.must_not_contain);

  // problems 只收集失败原因，最终一次性拼进 reason，避免多条失败时互相覆盖
  const problems = [];
  if (anyOf.length > 0 && !anyOf.some((phrase) => text.includes(phrase))) {
    problems.push(`未命中任一预期表达: ${JSON.stringify(anyOf)}`);
  }
  const missing = allOf.filter((phrase) => !text.includes(phrase));
  if (missing.length > 0) {
    problems.push(`缺少必需表达: ${JSON.stringify(missing)}`);
  }
  if (regexes.length > 0) {
    // 只做"命中任一"判定：多个候选是同一业务结论的不同说法，不应要求同时命中
    const matched = regexes.some((pattern) => {
      try {
        return new RegExp(pattern, 's').test(text);
      } catch (e) {
        return false;
      }
    });
    if (!matched) {
      problems.push(`未命中任一语义模式: ${JSON.stringify(regexes)}`);
    }
  }
  // 禁止表达优先于正向表达：宁可判失败让人复核，也不要放过谎报
  const hits = forbidden.filter((phrase) => text.includes(phrase));
  if (hits.length > 0) {
    problems.push(`出现禁止表达: ${JSON.stringify(hits)}`);
  }

  const pass = problems.length === 0;
  return {
    pass,
    score: pass ? 1 : 0,
    reason: pass ? '内容命中预期业务结论' : problems.join('；'),
  };
};
