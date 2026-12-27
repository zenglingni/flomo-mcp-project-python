"""智能增量测试的匹配规则单测（纯函数，不依赖 git 与网络）。

覆盖需求里的每一类变更场景：文档、src、deepeval_test、安全路径、非核心模块、
依赖清单、无法获取 diff、标签发布、手动强制全量。
"""
from __future__ import annotations

from scripts.change_scope import classify, decide


def test_docs_only_skips_business_tests() -> None:
    """仅文档变更：跳过业务/性能测试，也不触发红队。"""
    result = decide(classify(["README.md", "specs/alumni-favorites/spec.md", "notes/design.md"]))

    assert result["docs_only"] is True
    assert result["run_core"] is False
    assert result["run_deepeval"] is False
    assert result["run_alumni"] is False
    assert result["security"] is False


def test_src_change_runs_core_regression() -> None:
    """src/ 变更：完整核心回归 + 评测门禁。"""
    result = decide(classify(["src/agent_client.py"]))

    assert result["full"] is False
    assert result["run_core"] is True
    assert result["run_deepeval"] is True
    assert result["security"] is False


def test_deepeval_change_runs_asset_checks() -> None:
    """deepeval_test/ 变更：评测资产校验与用例有效性验证。"""
    result = decide(classify(["deepeval_test/judge.py", "tests/samples/long-tail.json"]))

    assert result["run_deepeval"] is True
    assert result["run_core"] is True
    assert result["security"] is False


def test_security_path_triggers_redteam() -> None:
    """安全相关源码变更：触发红队扫描。"""
    result = decide(classify(["src/security.py"]))

    assert result["security"] is True
    assert result["run_core"] is True


def test_redteam_tests_count_as_security() -> None:
    """红队用例自身变更同样属于安全路径。"""
    grouped = classify(["tests/redteam/test_redteam.py"])

    assert "security" in grouped


def test_alumni_module_only_runs_alumni_tests() -> None:
    """非核心业务模块（校友小程序）只跑自己的测试集。"""
    result = decide(classify(["alumni-miniapp/alumni_miniapp/feed.py"]))

    assert result["run_alumni"] is True
    assert result["run_core"] is False
    assert result["run_deepeval"] is False


def test_miniprogram_maps_to_alumni() -> None:
    """小程序前端变更归入校友模块，不误判为文档或核心。"""
    grouped = classify(["alumni-miniapp/miniprogram/pages/feed/index.js"])

    assert set(grouped) == {"alumni"}


def test_requirements_change_forces_full() -> None:
    """依赖清单变更影响全部测试可信度 → 全量。"""
    result = decide(classify(["requirements-dev.txt"]))

    assert result["full"] is True
    assert result["run_core"] is True
    assert result["run_alumni"] is True
    assert result["security"] is True


def test_ci_workflow_change_runs_core() -> None:
    """改 CI 自身必须跑核心回归自证。"""
    result = decide(classify([".github/workflows/python-ci.yml"]))

    assert result["run_core"] is True


def test_force_full_overrides_scope() -> None:
    """手动强制全量优先于任何增量判断。"""
    result = decide(classify(["README.md"]), force_full=True)

    assert result["full"] is True
    assert result["run_core"] is True
    assert result["run_alumni"] is True
    assert result["security"] is True


def test_unknown_diff_falls_back_to_full() -> None:
    """拿不到 diff（新分支/浅克隆/强推）按全量兜底。"""
    result = decide({}, diff_unknown=True)

    assert result["full"] is True
    assert result["run_core"] is True


def test_tag_release_runs_full() -> None:
    """标签发布事件按全量执行。"""
    result = decide(classify(["docs/a.md"]), is_tag=True)

    assert result["full"] is True


def test_other_module_change_runs_no_tests() -> None:
    """无 CI 覆盖的模块只记录，不误触发其他测试。"""
    result = decide(classify(["test_platform/app.py"]))

    assert result["run_core"] is False
    assert result["run_alumni"] is False
    assert result["security"] is False


def test_docs_with_alumni_is_not_docs_only() -> None:
    """文档与代码混合变更不能判成 docs-only。"""
    result = decide(classify(["README.md", "alumni-miniapp/alumni_miniapp/app.py"]))

    assert result["docs_only"] is False
    assert result["run_alumni"] is True
