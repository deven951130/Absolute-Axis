"""scripts/goals_sync.py 的 weekly 子指令（不連線，只測名稱對應）。"""
import importlib.util
import os

_spec = importlib.util.spec_from_file_location(
    "goals_sync", os.path.join(os.path.dirname(__file__), "..", "scripts", "goals_sync.py"))
goals_sync = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(goals_sync)


def test_resolve_weekly_projects_by_name():
    server = [{"id": "p1", "name": "DeviceHub"}, {"id": "p2", "name": "Absolute-Axis"}]
    body = {"week": "2026-W50", "source": "s", "projects": [
        {"name": " devicehub ", "goals": ["a"]},
        {"name": "不存在", "goals": ["b"]},
        {"project_id": "keep", "name": "Absolute-Axis", "goals": ["c"]},
    ]}
    out = goals_sync.resolve_weekly_projects(body, server)
    assert out["week"] == "2026-W50" and out["source"] == "s"
    assert out["projects"][0]["project_id"] == "p1"
    assert "project_id" not in out["projects"][1] and out["projects"][1]["name"] == "不存在"
    assert out["projects"][2]["project_id"] == "keep"  # 已指定 id 不覆寫
    assert "project_id" not in body["projects"][0]  # 不改動輸入


def test_weekly_posts_resolved_body(tmp_path, monkeypatch, capsys):
    f = tmp_path / "w.json"
    f.write_text('{"week": "2026-W50", "source": "s", "projects": [{"name": "DeviceHub", "goals": ["a"]}]}',
                 encoding="utf-8")
    calls = []

    def fake_api(method, path, body=None):
        calls.append((method, path, body))
        if method == "GET":
            return {"projects": [{"id": "p1", "name": "DeviceHub"}]}
        return {"status": "ok", "added": 1, "skipped": 0, "not_found": []}

    monkeypatch.setattr(goals_sync, "api", fake_api)
    goals_sync.weekly(str(f))
    assert calls[1][0:2] == ("POST", "/api/goals/weekly-import")
    assert calls[1][2]["projects"][0]["project_id"] == "p1"
    assert '"added": 1' in capsys.readouterr().out
