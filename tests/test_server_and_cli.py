"""Tests for MCP server tools, CLI commands, and skill helper."""

import importlib.util
import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from mcp.types import INVALID_PARAMS

from mcp_guap import auth, cli, server
from mcp_guap import guap_client as gc
from mcp_guap.server import McpError


@pytest.mark.asyncio
async def test_mcp_list_tasks_and_materials_expose_ids(monkeypatch):
    monkeypatch.setenv("GUAP_COOKIE", "PHPSESSID=test")

    async def fake_tasks(cookie, **kwargs):
        return [
            gc.Task(
                task_id=10,
                discipline="Физика",
                discipline_id=555,
                name="Лаба 1",
                status="Принят",
                points_earned="10",
                points_max="10",
                task_type="Лабораторная работа",
                deadline="01.04.2026",
                updated_at="30.03.2026",
                teacher="Сидоров С.С.",
                teacher_id=777,
            )
        ]

    async def fake_materials(cookie, **kwargs):
        return [
            gc.Material(
                download_url="https://pro.guap.ru/inside/student/materials/1/download",
                external_url=None,
                discipline="Физика",
                discipline_id=555,
                name="Конспект",
                added_at="01.03.2026",
                teacher="Сидоров С.С.",
                teacher_id=777,
            )
        ]

    monkeypatch.setattr(gc, "get_tasks_async", fake_tasks)
    monkeypatch.setattr(gc, "get_materials_async", fake_materials)

    tasks = await server.list_tasks()
    assert tasks[0]["discipline_id"] == 555
    assert tasks[0]["teacher_id"] == 777

    materials = await server.list_materials()
    assert materials[0]["discipline_id"] == 555
    assert materials[0]["teacher_id"] == 777


@pytest.mark.asyncio
async def test_mcp_authenticate_error_preserves_invalid_params_and_no_stdout(monkeypatch, capsys):
    async def fake_browser_auth(timeout=120):
        return {"success": False, "error": "Timeout"}

    monkeypatch.setattr(auth, "authenticate_with_browser", fake_browser_auth)

    with pytest.raises(McpError) as exc_info:
        await server.authenticate(timeout=10)

    assert exc_info.value.error.code == INVALID_PARAMS
    assert capsys.readouterr().out == ""


@pytest.mark.asyncio
async def test_mcp_check_auth_status_uses_env_cookie(monkeypatch):
    monkeypatch.setenv("GUAP_COOKIE", "PHPSESSID=env_cookie")
    seen = {}

    async def fake_check(cookie_string=None, check_lms=False):
        seen["cookie"] = cookie_string
        seen["check_lms"] = check_lms
        return {
            "valid": True,
            "lms_valid": True,
            "status_code": 200,
            "url": "https://pro.guap.ru/inside/profile",
        }

    monkeypatch.setattr(auth, "check_auth", fake_check)
    res = await server.check_auth_status()
    assert res["valid"] is True
    assert res["lms_valid"] is True
    assert seen["cookie"] == "PHPSESSID=env_cookie"
    assert seen["check_lms"] is True


@pytest.mark.asyncio
async def test_mcp_parse_id_validation():
    with pytest.raises(McpError) as exc_info:
        await server.get_task("not-a-number")
    assert exc_info.value.error.code == INVALID_PARAMS


def test_cli_uses_env_cookie_and_outputs_ids(monkeypatch, capsys):
    monkeypatch.setenv("GUAP_COOKIE", "PHPSESSID=cli_env")

    def fake_get_tasks(cookie, **kwargs):
        assert cookie == "PHPSESSID=cli_env"
        return [
            gc.Task(
                task_id=99,
                discipline="Алгоритмы",
                discipline_id=321,
                name="ДЗ 1",
                status=None,
                points_earned="0",
                points_max="10",
                task_type="Практика",
                deadline=None,
                updated_at="01.03.2026",
                teacher="Козлов К.К.",
                teacher_id=654,
            )
        ]

    monkeypatch.setattr(gc, "get_tasks", fake_get_tasks)
    args = SimpleNamespace(semester=None, subject=None, type=None, status=None, format="json")
    rc = cli.cmd_tasks(args)
    assert rc == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload[0]["subject_id"] == 321
    assert payload[0]["teacher_id"] == 654


def test_skill_helper_imports_cleanly():
    helper_path = Path(__file__).resolve().parents[1] / "mcp_guap" / "skill" / "scripts" / "guap_helper.py"
    spec = importlib.util.spec_from_file_location("guap_helper", helper_path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    assert hasattr(mod, "get_cookie")
