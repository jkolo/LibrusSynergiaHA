"""Pobieranie zalacznikow: walidacja adresu, przekierowania, HTML, nazwa pliku."""

from __future__ import annotations

import base64
from unittest.mock import MagicMock, patch

import pytest

from custom_components.librus_apix import (
    LibrusApiClient,
    _attachment_filename,
    attachment_path,
)

GOOD = "/wiadomosci/pobierz_zalacznik/111/777"


def _resp(status=200, headers=None, content=b"PDFDATA", text=""):
    r = MagicMock()
    r.status_code = status
    r.headers = headers or {}
    r.content = content
    r.text = text
    return r


@pytest.fixture
def client():
    c = LibrusApiClient("user", "pass")
    c._client = MagicMock()
    c._token = "fake"
    with patch.object(c, "_apply_headers"):
        yield c


def _session(client, responses):
    """Zwraca mocka sesji, ktora odpowiada kolejno na get/post."""
    session = client._client._session
    it = iter(responses)
    session.get = MagicMock(side_effect=lambda *a, **k: next(it))
    session.post = MagicMock(side_effect=lambda *a, **k: next(it))
    return session


def test_attachment_path_accepts_only_download_path():
    assert attachment_path(GOOD) == GOOD
    assert attachment_path("https://synergia.librus.pl" + GOOD) == GOOD
    assert attachment_path("https://evil.example" + GOOD) is None
    assert attachment_path("https://synergia.librus.pl.evil.example" + GOOD) is None
    assert attachment_path("/wiadomosci/pobierz_zalacznik/1/2/3") is None
    assert attachment_path("/uczen/index") is None


async def test_foreign_url_sends_no_request(hass, client):
    session = _session(client, [])
    assert await client.async_download_attachment("https://evil.example/x") is None
    session.get.assert_not_called()
    session.post.assert_not_called()


async def test_direct_download(hass, client):
    _session(client, [_resp(headers={
        "Content-Type": "application/pdf",
        "Content-Disposition": 'attachment; filename="protokol.pdf"',
    })])
    result = await client.async_download_attachment(GOOD)
    assert result["filename"] == "protokol.pdf"
    assert result["content_type"] == "application/pdf"
    assert base64.b64decode(result["data"]) == b"PDFDATA"


async def test_redirect_to_foreign_host_aborted(hass, client):
    session = _session(client, [
        _resp(302, {"Location": "https://sandbox.librus.pl/index.php?action=CSTryToDownload&singleUseKey=k"}),
        _resp(302, {"Location": "https://evil.example/steal"}),
    ])
    assert await client.async_download_attachment(GOOD) is None
    urls = [c.args[0] for c in session.get.call_args_list]
    assert "https://evil.example/steal" not in urls
    for c in session.get.call_args_list + session.post.call_args_list:
        assert c.kwargs["allow_redirects"] is False


async def test_first_redirect_to_foreign_host_aborted(hass, client):
    session = _session(client, [_resp(302, {"Location": "http://synergia.librus.pl/x"})])
    assert await client.async_download_attachment(GOOD) is None
    assert session.get.call_count == 1


async def test_too_many_redirects_aborted(hass, client):
    hop = _resp(302, {"Location": "https://sandbox.librus.pl/other"})
    session = _session(client, [
        _resp(302, {"Location": "https://sandbox.librus.pl/a"}),
        hop, hop, hop, hop, hop,
    ])
    assert await client.async_download_attachment(GOOD) is None
    assert session.get.call_count <= 5


async def test_html_response_fails(hass, client):
    _session(client, [_resp(headers={"Content-Type": "text/html; charset=utf-8"},
                            content=b"<html>login</html>")])
    assert await client.async_download_attachment(GOOD) is None


async def test_html_body_without_content_type_fails(hass, client):
    _session(client, [_resp(headers={"Content-Type": "application/octet-stream"},
                            content=b"\n<!DOCTYPE html><html>")])
    assert await client.async_download_attachment(GOOD) is None


def test_filename_rfc2231():
    cd = "attachment; filename*=UTF-8''za%C5%82%C4%85cznik%20%C5%BC.pdf"
    assert _attachment_filename(cd, GOOD) == "załącznik ż.pdf"


def test_filename_sanitized():
    assert _attachment_filename('attachment; filename="../../etc/passwd"', GOOD) == "passwd"
    assert _attachment_filename('attachment; filename="..\\..\\x.pdf"', GOOD) == "x.pdf"
    assert _attachment_filename("", GOOD) == "777"


def test_filename_raw_utf8_header():
    raw = 'attachment; filename="żółw.pdf"'.encode("utf-8").decode("latin-1")
    assert _attachment_filename(raw, GOOD) == "żółw.pdf"
