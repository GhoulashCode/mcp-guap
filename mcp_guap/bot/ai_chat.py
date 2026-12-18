"""Pluggable AI chat engine with native GUAP tool calling (OpenAI-compatible / Gemini / Ollama)."""

from __future__ import annotations

import ipaddress
import json
import logging
import re
import socket
from dataclasses import asdict, is_dataclass
from datetime import date
from typing import Any
from urllib.parse import parse_qs, unquote, urlparse

import httpx
from bs4 import BeautifulSoup

from .. import auth as guap_auth
from .. import dashboard as guap_dashboard
from .. import guap_client as gc
from .. import lms_client as lms
from .. import reader as guap_reader
from .config import AiConfig
from .session import GuapSessionManager

logger = logging.getLogger(__name__)

MAX_TOOL_RESULT_CHARS = 12_000

SYSTEM_PROMPT_TEMPLATE = (
    "Ты — персональный учебный ассистент студента ГУАП в Telegram. "
    "У тебя есть доступ к инструментам личного кабинета pro.guap.ru, Moodle LMS lms.guap.ru, "
    "а также к поиску в интернете (web_search и fetch_webpage) для любых внешних вопросов "
    "(адреса корпусов, кабинеты деканатов на guap.ru, контакты, справка). "
    "Сегодняшняя дата: {today}. "
    "Полезные официальные страницы ГУАП для fetch_webpage: "
    "https://new.guap.ru/i01/contacts (Институт 1 — ИАП, аэрокосмических приборов и систем), "
    "https://new.guap.ru/i02/contacts .. i09/contacts (другие институты), "
    "https://new.guap.ru/contacts (общие контакты ГУАП). "
    "Отвечай по-русски, кратко, структурированно и по делу (формат удобный для чтения в Telegram). "
    "Если данных нет в ЛК ГУАП и вопрос про публичную информацию "
    "(например, кабинет деканата или адрес корпуса) — "
    "сразу используй fetch_webpage / web_search, не заставляй пользователя переспрашивать."
)


def _is_safe_public_url(url: str) -> bool:
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        return False
    host = parsed.hostname.lower()
    if host in ("localhost", "localhost.localdomain") or host.endswith(".local"):
        return False
    try:
        infos = socket.getaddrinfo(host, None)
    except OSError:
        return False
    for info in infos:
        ip_str = info[4][0]
        try:
            ip = ipaddress.ip_address(ip_str)
        except ValueError:
            return False
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_multicast or ip.is_reserved:
            return False
    return True


async def web_search_async(query: str, max_results: int = 5) -> dict[str, Any]:
    """Search the web via DuckDuckGo HTML endpoint (no API key required)."""
    limit = max(1, min(max_results, 8))
    async with httpx.AsyncClient(
        follow_redirects=True,
        timeout=12.0,
        headers={"User-Agent": guap_auth.DEFAULT_USER_AGENT},
    ) as client:
        r = await client.post(
            "https://html.duckduckgo.com/html/",
            data={"q": query, "kl": "ru-ru"},
        )
        if r.status_code != 200:
            return {
                "results": [],
                "note": (
                    f"Web search returned HTTP {r.status_code} (rate-limited for server IP). "
                    "Do NOT retry web_search; use fetch_webpage directly on official pages "
                    "(e.g. https://new.guap.ru/i01/contacts for Институт 1 ИАП)."
                ),
            }

    soup = BeautifulSoup(r.text, "lxml")
    results: list[dict[str, str]] = []
    for block in soup.select(".result"):
        link = block.select_one("a.result__a")
        if not link:
            continue
        raw_href = (link.get("href") or "").strip()
        if "uddg=" in raw_href:
            qs = parse_qs(urlparse(raw_href).query)
            href = unquote(qs.get("uddg", [raw_href])[0])
        else:
            href = raw_href
        if not href.startswith(("http://", "https://")):
            continue
        title = re.sub(r"\s+", " ", link.get_text(" ", strip=True)).strip()
        snip_el = block.select_one(".result__snippet")
        snippet = re.sub(r"\s+", " ", snip_el.get_text(" ", strip=True)).strip() if snip_el else ""
        results.append({"title": title, "url": href, "snippet": snippet})
        if len(results) >= limit:
            break
    if not results:
        return {
            "results": [],
            "note": "No search results returned. Try fetch_webpage directly on the official URL.",
        }
    return {"results": results}


async def fetch_webpage_async(url: str, max_chars: int = 6000) -> dict[str, Any]:
    """Fetch a public webpage and extract clean readable text."""
    url = url.strip()
    if not _is_safe_public_url(url):
        raise ValueError(f"URL is not allowed or not a public HTTP(S) address: {url}")

    async with httpx.AsyncClient(
        follow_redirects=True,
        timeout=15.0,
        headers={"User-Agent": guap_auth.DEFAULT_USER_AGENT},
    ) as client:
        r = await client.get(url)
        r.raise_for_status()
        final_url = str(r.url)
        if not _is_safe_public_url(final_url):
            raise ValueError(f"Redirected to non-public address: {final_url}")
        ct = r.headers.get("content-type", "").lower()
        if "text/html" not in ct and "text/plain" not in ct:
            raise ValueError(f"Unsupported content-type for webpage fetch: {ct}")

    soup = BeautifulSoup(r.text, "lxml")
    for tag in soup(["script", "style", "noscript", "svg", "nav", "footer"]):
        tag.decompose()
    lines = [re.sub(r"\s+", " ", line).strip() for line in soup.get_text("\n").split("\n")]
    clean = "\n".join(line for line in lines if line)
    cap = max(500, min(max_chars, 12_000))
    return {
        "url": final_url,
        "title": soup.title.get_text(" ", strip=True) if soup.title else "",
        "text": clean[:cap],
        "truncated": len(clean) > cap,
    }


def _to_jsonable(obj: Any) -> Any:
    if is_dataclass(obj) and not isinstance(obj, type):
        return asdict(obj)
    if isinstance(obj, list):
        return [_to_jsonable(x) for x in obj]
    if isinstance(obj, dict):
        return {k: _to_jsonable(v) for k, v in obj.items()}
    return obj


def _tool_schemas() -> list[dict[str, Any]]:
    return [
        {
            "type": "function",
            "function": {
                "name": "get_study_dashboard",
                "description": (
                    "Unified overview of pro.guap.ru + lms.guap.ru: overdue and upcoming tasks, "
                    "today/tomorrow schedule, exam session, unread notices, LMS deadlines and chats."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "days_ahead": {"type": "integer", "default": 7},
                        "include_lms": {"type": "boolean", "default": True},
                    },
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "list_tasks",
                "description": (
                    "List student tasks on pro.guap.ru. show_status: "
                    "0=all, 1=without report, 2=waiting review, 3=accepted, 4=rejected, 5=not accepted."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "semester": {"type": "integer"},
                        "subject_id": {"type": "integer"},
                        "show_status": {"type": "integer"},
                    },
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "get_task",
                "description": (
                    "Get full task details (description, extra materials, submitted reports) by task_id."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {"task_id": {"type": "integer"}},
                    "required": ["task_id"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "get_schedule",
                "description": (
                    "Get class schedule for a date ('YYYY-MM-DD', default today) in 'day' or 'week' mode."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "date": {"type": "string"},
                        "mode": {"type": "string", "enum": ["day", "week"], "default": "day"},
                    },
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "get_session_schedule",
                "description": "Get exam session schedule (dates, shifts, rooms, teachers).",
                "parameters": {"type": "object", "properties": {}},
            },
        },
        {
            "type": "function",
            "function": {
                "name": "get_notices",
                "description": "Get announcements/notices on pro.guap.ru.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "unread_only": {"type": "boolean", "default": False},
                    },
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "get_marks",
                "description": "Get record-book marks (зачётная книжка) on pro.guap.ru.",
                "parameters": {
                    "type": "object",
                    "properties": {"semester": {"type": "integer"}},
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "get_journal",
                "description": "Get attendance and score journals on pro.guap.ru.",
                "parameters": {
                    "type": "object",
                    "properties": {"semester": {"type": "integer"}},
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "list_reports",
                "description": "List all submitted reports on pro.guap.ru.",
                "parameters": {
                    "type": "object",
                    "properties": {"status": {"type": "integer"}},
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "list_materials",
                "description": "List study materials and download URLs on pro.guap.ru.",
                "parameters": {
                    "type": "object",
                    "properties": {"subject_id": {"type": "integer"}},
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "get_my_profile",
                "description": "Get student's profile (full name, group, student book number, specialty).",
                "parameters": {"type": "object", "properties": {}},
            },
        },
        {
            "type": "function",
            "function": {
                "name": "get_my_group_order",
                "description": "Get student's ordinal number in their group list.",
                "parameters": {"type": "object", "properties": {}},
            },
        },
        {
            "type": "function",
            "function": {
                "name": "lms_list_courses",
                "description": "List enrolled Moodle LMS courses on lms.guap.ru with progress.",
                "parameters": {"type": "object", "properties": {}},
            },
        },
        {
            "type": "function",
            "function": {
                "name": "lms_get_course",
                "description": "Get sections and activities of a Moodle course by course_id.",
                "parameters": {
                    "type": "object",
                    "properties": {"course_id": {"type": "integer"}},
                    "required": ["course_id"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "lms_list_events",
                "description": "List upcoming LMS calendar events, tests, and deadlines.",
                "parameters": {
                    "type": "object",
                    "properties": {"limit": {"type": "integer", "default": 20}},
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "lms_get_grades",
                "description": (
                    "Get LMS grades overview (omit course_id) or course gradebook (provide course_id)."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {"course_id": {"type": "integer"}},
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "lms_get_notifications",
                "description": "Get LMS notifications and messages/conversations from teachers.",
                "parameters": {"type": "object", "properties": {}},
            },
        },
        {
            "type": "function",
            "function": {
                "name": "read_material",
                "description": "Download and extract text from a PDF/DOCX/PPTX/TXT material URL.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "url": {"type": "string"},
                        "max_chars": {"type": "integer", "default": 10000},
                    },
                    "required": ["url"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "web_search",
                "description": (
                    "Search the internet (DuckDuckGo) for public info like GUAP dean's office room/address "
                    "(e.g. 'ГУАП деканат ИАП кабинет адрес'), campus contacts, or study references."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "query": {"type": "string"},
                        "max_results": {"type": "integer", "default": 5},
                    },
                    "required": ["query"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "fetch_webpage",
                "description": (
                    "Fetch a public webpage (e.g. guap.ru page from web_search) and extract its text."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "url": {"type": "string"},
                        "max_chars": {"type": "integer", "default": 6000},
                    },
                    "required": ["url"],
                },
            },
        },
    ]


class AiChatEngine:
    """Multi-turn conversational AI assistant backed by OpenAI-compatible tool calling."""

    def __init__(
        self,
        config: AiConfig,
        session: GuapSessionManager,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.config = config
        self.session = session
        self._transport = transport
        self._histories: dict[int, list[dict[str, Any]]] = {}

    @property
    def enabled(self) -> bool:
        return self.config.enabled

    def clear_history(self, chat_id: int) -> None:
        self._histories.pop(chat_id, None)

    async def _execute_tool(self, name: str, args: dict[str, Any]) -> Any:
        s = self.session
        if name == "get_study_dashboard":
            return await s.call_pro(
                lambda ck: guap_dashboard.get_study_dashboard_async(
                    ck,
                    days_ahead=int(args.get("days_ahead", 7)),
                    include_lms=bool(args.get("include_lms", True)),
                )
            )
        if name == "list_tasks":
            return await s.call_pro(
                lambda ck: gc.get_tasks_async(
                    ck,
                    semester=args.get("semester"),
                    subject=args.get("subject_id"),
                    show_status=args.get("show_status"),
                )
            )
        if name == "get_task":
            return await s.call_pro(lambda ck: gc.get_task_async(ck, int(args["task_id"])))
        if name == "get_schedule":
            return await s.call_pro(
                lambda ck: gc.get_schedule_async(
                    ck,
                    target_date=args.get("date"),
                    mode=str(args.get("mode", "day")),
                )
            )
        if name == "get_session_schedule":
            return await s.call_pro(lambda ck: gc.get_session_schedule_async(ck))
        if name == "get_notices":
            return await s.call_pro(
                lambda ck: gc.get_notices_async(ck, unread_only=bool(args.get("unread_only", False)))
            )
        if name == "get_marks":
            return await s.call_pro(lambda ck: gc.get_marks_async(ck, semester=args.get("semester")))
        if name == "get_journal":
            return await s.call_pro(lambda ck: gc.get_journal_async(ck, semester=args.get("semester")))
        if name == "list_reports":
            return await s.call_pro(lambda ck: gc.get_reports_async(ck, status=args.get("status")))
        if name == "list_materials":
            return await s.call_pro(lambda ck: gc.get_materials_async(ck, subject=args.get("subject_id")))
        if name == "get_my_profile":
            return await s.call_pro(lambda ck: gc.get_profile_async(ck))
        if name == "get_my_group_order":
            return await s.call_pro(lambda ck: gc.get_group_order_async(ck))
        if name == "lms_list_courses":
            return await s.call_lms(lambda: lms.lms_get_courses_async())
        if name == "lms_get_course":
            return await s.call_lms(lambda: lms.lms_get_course_async(int(args["course_id"])))
        if name == "lms_list_events":
            return await s.call_lms(lambda: lms.lms_get_events_async(limit=int(args.get("limit", 20))))
        if name == "lms_get_grades":
            cid = args.get("course_id")
            if cid is None:
                return await s.call_lms(lambda: lms.lms_get_grades_overview_async())
            return await s.call_lms(lambda: lms.lms_get_course_grades_async(int(cid)))
        if name == "lms_get_notifications":
            return await s.call_lms(lambda: lms.lms_get_notifications_async())
        if name == "read_material":
            url = str(args["url"])
            max_chars = min(int(args.get("max_chars", 10_000)), 25_000)
            return await s.call_pro(
                lambda ck: guap_reader.read_material_async(url, cookie=ck, max_chars=max_chars)
            )
        if name == "web_search":
            return await web_search_async(str(args["query"]), max_results=int(args.get("max_results", 5)))
        if name == "fetch_webpage":
            return await fetch_webpage_async(str(args["url"]), max_chars=int(args.get("max_chars", 6000)))

        raise ValueError(f"Unknown tool: {name}")

    async def reply(self, chat_id: int, user_text: str) -> str:
        """Send a user message through the LLM + GUAP tool-calling loop and return the assistant reply."""
        if not self.enabled:
            return (
                "ИИ-чат пока не настроен. Чтобы включить его, добавь в .env ключ "
                "`GEMINI_API_KEY` (или `AI_API_KEY` + `AI_BASE_URL` + `AI_MODEL`) и перезапусти бота.\n\n"
                "Все кнопки и команды (/dashboard, /schedule, /tasks, /lms, /session, /notices) "
                "уже работают без ключа ИИ!"
            )

        history = self._histories.setdefault(chat_id, [])
        history.append({"role": "user", "content": user_text})
        # Trim rolling history to avoid unbounded growth
        if len(history) > self.config.max_history_messages:
            del history[: len(history) - self.config.max_history_messages]

        system_msg = {
            "role": "system",
            "content": SYSTEM_PROMPT_TEMPLATE.format(today=date.today().isoformat()),
        }
        working_messages: list[dict[str, Any]] = [system_msg, *history]
        tools = _tool_schemas()

        endpoint = f"{self.config.base_url}/chat/completions"
        headers = {
            "Authorization": f"Bearer {self.config.api_key}",
            "Content-Type": "application/json",
        }

        async with httpx.AsyncClient(timeout=35.0, transport=self._transport) as client:
            for _ in range(self.config.max_tool_rounds):
                payload = {
                    "model": self.config.model,
                    "messages": working_messages,
                    "tools": tools,
                    "tool_choice": "auto",
                }
                try:
                    r = await client.post(endpoint, headers=headers, json=payload)
                    r.raise_for_status()
                except httpx.TimeoutException:
                    return (
                        "⏳ Модель ИИ отвечала слишком долго (таймаут). "
                        "Попробуй повторить запрос или сократить вопрос."
                    )
                body = r.json()
                choice = (body.get("choices") or [{}])[0]
                msg = choice.get("message") or {}
                tool_calls = msg.get("tool_calls") or []

                if not tool_calls:
                    content = (msg.get("content") or "").strip() or "Не удалось сформировать ответ."
                    history.append({"role": "assistant", "content": content})
                    return content

                # Append assistant tool-call turn and execute requested GUAP tools
                assistant_turn: dict[str, Any] = {
                    "role": "assistant",
                    "content": msg.get("content") or "",
                    "tool_calls": tool_calls,
                }
                if msg.get("reasoning_content") is not None:
                    assistant_turn["reasoning_content"] = msg["reasoning_content"]
                working_messages.append(assistant_turn)

                for tc in tool_calls:
                    fn = tc.get("function") or {}
                    fn_name = str(fn.get("name") or "")
                    raw_args = fn.get("arguments") or "{}"
                    try:
                        parsed_args = json.loads(raw_args) if isinstance(raw_args, str) else dict(raw_args)
                    except json.JSONDecodeError:
                        parsed_args = {}

                    try:
                        logger.info("AI chat calling tool %s(%s)", fn_name, parsed_args)
                        tool_res = await self._execute_tool(fn_name, parsed_args)
                        serialized = json.dumps(_to_jsonable(tool_res), ensure_ascii=False)
                    except Exception as exc:
                        serialized = json.dumps({"error": str(exc)}, ensure_ascii=False)

                    if len(serialized) > MAX_TOOL_RESULT_CHARS:
                        serialized = serialized[:MAX_TOOL_RESULT_CHARS] + "... [truncated]"

                    working_messages.append(
                        {
                            "role": "tool",
                            "tool_call_id": tc.get("id") or fn_name,
                            "name": fn_name,
                            "content": serialized,
                        }
                    )

            # Final synthesis call without tools so the user always gets a helpful answer
            try:
                final_r = await client.post(
                    endpoint,
                    headers=headers,
                    json={"model": self.config.model, "messages": working_messages},
                )
                final_r.raise_for_status()
                final_msg = ((final_r.json().get("choices") or [{}])[0]).get("message") or {}
                final_content = (final_msg.get("content") or "").strip()
                if final_content:
                    history.append({"role": "assistant", "content": final_content})
                    return final_content
            except Exception:
                pass

        fallback = "Не удалось завершить ответ после нескольких шагов. Попробуй уточнить вопрос."
        history.append({"role": "assistant", "content": fallback})
        return fallback
