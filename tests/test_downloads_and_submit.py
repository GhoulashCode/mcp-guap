"""Tests for download security, filename handling, streaming limits, and report submission."""

import httpx
import pytest

from mcp_guap import guap_client as gc


def test_classify_url_blocks_cookie_leak_and_schemes():
    # Regression: attacker URL containing 'pro.guap.ru' in query/path must NOT be classified as 'guap'
    assert gc._classify_url("https://evil.example/?pro.guap.ru") == "direct"
    assert gc._classify_url("https://pro.guap.ru.evil.example/inside/file") == "direct"
    assert gc._classify_url("http://pro.guap.ru/inside/student/materials/1/download") == "direct"
    assert gc._classify_url("https://pro.guap.ru/inside/student/materials/1/download") == "guap"
    assert gc._classify_url("https://drive.google.com/file/d/abc123/view") == "gdrive"

    with pytest.raises(ValueError):
        gc._validate_download_url("file:///etc/passwd")


def test_filename_from_response_mime_and_sanitization():
    r_xlsx = httpx.Response(
        200,
        request=httpx.Request("GET", "https://example.com/download"),
        headers={"content-type": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"},
    )
    assert gc._filename_from_response(r_xlsx, fallback="table") == "table.xlsx"

    r_pptx = httpx.Response(
        200,
        request=httpx.Request("GET", "https://example.com/download"),
        headers={"content-type": "application/vnd.openxmlformats-officedocument.presentationml.presentation"},
    )
    assert gc._filename_from_response(r_pptx, fallback="slides") == "slides.pptx"

    r_cyrillic = httpx.Response(
        200,
        request=httpx.Request("GET", "https://pro.guap.ru/inside/student/materials/1/download"),
        headers={"content-disposition": "attachment; filename*=UTF-8''%D0%9B%D0%B0%D0%B1%D0%B0_1.pdf"},
    )
    assert gc._filename_from_response(r_cyrillic) == "Лаба_1.pdf"

    # Path traversal must be stripped to bare filename
    assert gc._safe_filename("../../etc/passwd") == "passwd"


@pytest.mark.asyncio
async def test_download_never_sends_cookie_to_attacker_host(tmp_path):
    seen_cookie_header = None

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal seen_cookie_header
        seen_cookie_header = request.headers.get("cookie")
        return httpx.Response(200, content=b"%PDF-1.4 fake", headers={"content-type": "application/pdf"})

    res = await gc.download_material_async(
        "PHPSESSID=TOPSECRET",
        "https://evil.example/?pro.guap.ru",
        save_dir=str(tmp_path),
        transport=httpx.MockTransport(handler),
    )
    assert seen_cookie_header is None
    assert res["size"] == len(b"%PDF-1.4 fake")


@pytest.mark.asyncio
async def test_download_guap_rejects_html_and_enforces_size_limit(tmp_path):
    def html_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text="<html>Not a file</html>", headers={"content-type": "text/html"})

    with pytest.raises(gc.GuapDownloadError):
        await gc.download_material_async(
            "PHPSESSID=ok",
            "https://pro.guap.ru/inside/student/materials/1/download",
            save_dir=str(tmp_path),
            transport=httpx.MockTransport(html_handler),
        )

    def big_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=b"x" * 2048, headers={"content-type": "application/pdf"})

    with pytest.raises(gc.GuapDownloadError):
        await gc.download_material_async(
            "PHPSESSID=ok",
            "https://pro.guap.ru/inside/student/materials/1/download",
            save_dir=str(tmp_path),
            max_bytes=1024,
            transport=httpx.MockTransport(big_handler),
        )


@pytest.mark.asyncio
async def test_submit_report_success_and_missing_csrf(tmp_path):
    report_file = tmp_path / "lab1.pdf"
    report_file.write_bytes(b"%PDF-1.4 content")

    task_html = """
    <html><body>
      <h3 class="page__title">Lab 1</h3>
      <form id="add-report-form" action="/inside/student/reports/101/store" method="post">
        <input type="hidden" name="token" value="tok-999" />
      </form>
    </body></html>
    """
    post_ok_html = """
    <html><body><div class="alert-success">Отчет успешно загружен</div></body></html>
    """

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "GET":
            return httpx.Response(200, text=task_html, headers={"content-type": "text/html"})
        assert request.method == "POST"
        assert request.url.path == "/inside/student/reports/101/store"
        body = request.content.decode("utf-8", errors="ignore")
        assert "tok-999" in body
        assert "Готово" in body
        return httpx.Response(200, text=post_ok_html, headers={"content-type": "text/html"})

    res = await gc.submit_report_async(
        "PHPSESSID=ok",
        101,
        str(report_file),
        comment="Готово",
        transport=httpx.MockTransport(handler),
    )
    assert res["success"] is True
    assert res["messages"] == ["Отчет успешно загружен"]

    # Missing CSRF token raises GuapSubmitError
    no_csrf_transport = httpx.MockTransport(
        lambda r: httpx.Response(
            200, text="<html><h3>No form</h3></html>", headers={"content-type": "text/html"}
        )
    )
    with pytest.raises(gc.GuapSubmitError):
        await gc.submit_report_async("PHPSESSID=ok", 101, str(report_file), transport=no_csrf_transport)
