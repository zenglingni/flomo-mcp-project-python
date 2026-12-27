"""并发控制的静态校验与取消收尾单测。

工作流表达式无法在本地执行，因此这里做两件事：
1. 静态断言四条流水线的 concurrency 配置带齐「分支可取消 + 标签/手动/定时隔离」的守卫；
2. 单测取消收尾脚本只删半成品，不碰已完成产物。
"""
from __future__ import annotations

from pathlib import Path

from scripts.cancel_cleanup import clean, find_partial

ROOT = Path(__file__).resolve().parents[1]
WORKFLOWS = [
    ".github/workflows/python-ci.yml",
    ".github/workflows/deepeval-nightly.yml",
    ".github/workflows/l5-nightly.yml",
    ".github/workflows/redteam-nightly.yml",
]


def _text(path: str) -> str:
    return (ROOT / path).read_text(encoding="utf-8")


def test_all_workflows_have_guarded_concurrency() -> None:
    """四条流水线都必须有并发控制，且带标签/事件隔离守卫。"""
    for workflow in WORKFLOWS:
        text = _text(workflow)
        assert "concurrency:" in text, workflow
        assert "github.workflow" in text, workflow
        assert "github.ref" in text, workflow
        assert "refs/tags/" in text, workflow          # 标签发布不得被取消
        assert "github.run_id" in text, workflow        # 手动/定时分组唯一
        assert "cancel-in-progress" in text, workflow


def test_trigger_conditions_unchanged() -> None:
    """并发控制不得改动既有触发条件。"""
    ci = _text(".github/workflows/python-ci.yml")
    assert 'branches: [ "main" ]' in ci
    assert 'tags: [ "v*" ]' in ci
    assert "pull_request:" in ci
    assert "workflow_dispatch:" in ci

    for workflow in WORKFLOWS[1:]:
        text = _text(workflow)
        assert "schedule:" in text, workflow
        assert "cron:" in text, workflow
        assert "workflow_dispatch:" in text, workflow


def test_cancel_cleanup_only_removes_partials(tmp_path) -> None:
    """收尾只删 0 字节与 .tmp/.partial，非空报告必须保留。"""
    reports = tmp_path / "reports"
    reports.mkdir()
    good = reports / "junit.xml"
    good.write_text("<testsuite/>", encoding="utf-8")
    (reports / "empty.xml").write_text("", encoding="utf-8")
    (reports / "half.tmp").write_text("partial", encoding="utf-8")
    (reports / "nested").mkdir()
    (reports / "nested" / "x.partial").write_text("partial", encoding="utf-8")

    partials = find_partial(tmp_path)
    removed = clean(tmp_path)

    assert len(partials) == 3
    assert sorted(path.name for path in removed) == ["empty.xml", "half.tmp", "x.partial"]
    assert good.exists()


def test_cancel_cleanup_is_idempotent(tmp_path) -> None:
    """重复收尾不应报错，也不产生新的删除。"""
    (tmp_path / "reports").mkdir()
    (tmp_path / "reports" / "a.tmp").write_text("x", encoding="utf-8")

    assert len(clean(tmp_path)) == 1
    assert clean(tmp_path) == []


def test_cancel_cleanup_ignores_missing_dirs(tmp_path) -> None:
    """产物目录不存在时静默跳过（如文档变更导致的测试跳过）。"""
    assert find_partial(tmp_path) == []
