"""M1：用例列表四态、CRUD、重复编号、删除保护、复制与停用。"""
from __future__ import annotations

from fastapi.testclient import TestClient

from test_platform import db


def create_payload(**kwargs) -> dict:
    data = {
        "id": "DE-99",
        "name": "新建的用例",
        "category": "核心功能",
        "severity": "P1",
        "input": "帮我搜索关键词「MCP」的笔记",
        "expected_output": "返回 1 条 MCP 笔记",
        "tools": ["search_note"],
        "enabled": "1",
    }
    data.update(kwargs)
    return data


def test_list_shows_seed_cases(client: TestClient):
    html = client.get("/cases").text
    assert "DE-01" in html
    assert "共 11 条" in html
    # 期望工具按调用顺序展示
    assert "search_note" in html


def test_search_without_match_shows_guidance(client: TestClient):
    html = client.get("/cases", params={"q": "不存在的关键词"}).text
    assert "没有匹配的用例" in html
    assert "清空筛选" in html


def test_filter_by_level(client: TestClient):
    html = client.get("/cases", params={"level": "P0"}).text
    # 种子数据里 DE-01 是 P0，DE-06 是 P1
    assert "DE-01" in html
    assert "DE-06" not in html


def test_empty_state_when_no_cases(empty_client: TestClient):
    html = empty_client.get("/cases").text
    assert "还没有用例" in html
    assert "创建第一条用例" in html


def test_create_case_redirects_and_appears(client: TestClient):
    resp = client.post("/cases/new", data=create_payload(), follow_redirects=False)
    assert resp.status_code == 303
    assert resp.headers["location"] == "/cases?flash=created&hl=DE-99"
    assert "DE-99" in client.get("/cases").text


def test_duplicate_id_shows_inline_error(client: TestClient):
    resp = client.post("/cases/new", data=create_payload(id="DE-01"))
    assert resp.status_code == 422
    assert "用例编号已存在" in resp.text
    # 已填内容必须保留，不能因为报错让用户重填
    assert 'value="新建的用例"' in resp.text


def test_edit_error_keeps_values(client: TestClient):
    resp = client.post(
        "/cases/DE-01/edit",
        data=create_payload(id="DE-01", name="改名后的用例", input=""),
    )
    assert resp.status_code == 422
    assert 'value="改名后的用例"' in resp.text
    assert "输入指令不能为空" in resp.text


def test_edit_updates_list(client: TestClient):
    resp = client.post(
        "/cases/DE-05/edit",
        data=create_payload(id="DE-05", name="改名后的用例"),
        follow_redirects=False,
    )
    assert resp.status_code == 303
    assert "改名后的用例" in client.get("/cases").text


def test_delete_allowed_even_with_history(client: TestClient, db_path):
    """有执行记录的用例也能删；历史结果行保留，详情页用兜底名称显示。"""
    conn = db.connect(db_path)
    conn.execute(
        "INSERT INTO test_runs (id, status, mode, total, passed) VALUES (1,'passed','offline',1,1)"
    )
    conn.execute(
        "INSERT INTO run_results (run_id, case_id, status, success) VALUES (1,'DE-01','passed',1)"
    )
    conn.commit()
    conn.close()

    resp = client.post("/cases/DE-01/delete", follow_redirects=False)
    assert resp.status_code == 303
    assert resp.headers["location"] == "/cases?flash=deleted"
    assert "DE-01" not in client.get("/cases").text

    # 历史仍可追溯：结果行没被删，名称显示兜底文案
    detail = client.get("/runs/1").text
    assert "（用例已删除）" in detail
    assert "通过率" in detail


def test_delete_ok_when_unreferenced(client: TestClient):
    client.post("/cases/new", data=create_payload())
    resp = client.post("/cases/DE-99/delete", follow_redirects=False)
    assert resp.status_code == 303
    assert resp.headers["location"] == "/cases?flash=deleted"
    assert "DE-99" not in client.get("/cases").text


def test_duplicate_creates_suffixed_case(client: TestClient):
    resp = client.post("/cases/DE-01/duplicate", follow_redirects=False)
    assert resp.status_code == 303
    assert resp.headers["location"].startswith("/cases/DE-01-COPY/edit")
    html = client.get("/cases").text
    assert "DE-01-COPY" in html


def test_toggle_disables_case(client: TestClient):
    client.post("/cases/DE-02/toggle", data={"enabled": "0"})
    assert "（已停用）" in client.get("/cases").text


def test_edit_missing_case_returns_404_page(client: TestClient):
    resp = client.get("/cases/NOPE/edit")
    assert resp.status_code == 404
    assert "用例不存在" in resp.text or "页面不存在" in resp.text


def test_form_hint_teaches_quoting_rule(client: TestClient):
    """写动作必须用「」包住内容——这是离线回放能识别的前提，表单页要把规则说透。"""
    html = client.get("/cases/new").text
    assert "写法示例" in html
    assert "写入「今天完成了评测接入」" in html
    assert "会反问而不是执行" in html
