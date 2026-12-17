/**
 * @file content.js
 * @desc 内容语义断言：允许同一业务结论的多种自然语言表达。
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
module.exports = (output, context) => {
  const vars = context.vars || {};
  const text = String(output || '');

  const parse = (value) =>
    String(value || '')
      .split('||')
      .map((item) => item.trim())
      .filter(Boolean);

  const anyOf = parse(vars.must_contain_any);
  const allOf = parse(vars.must_contain_all);
  const regexes = parse(vars.must_match_any);
  const forbidden = parse(vars.must_not_contain);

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
