"""Pobieranie zalacznikow: walidacja adresu, przekierowania, HTML, nazwa pliku."""

from __future__ import annotations

import base64
from unittest.mock import MagicMock, patch

import pytest
from librus_apix.exceptions import TokenError

from custom_components.librus_apix import (
    AttachmentDownloadError,
    LibrusApiClient,
    _attachment_filename,
    _is_librus_url,
    attachment_path,
)

GOOD = "/wiadomosci/pobierz_zalacznik/111/777"
TRY = "https://sandbox.librus.pl/index.php?action=CSTryToDownload&singleUseKey=k"
CHECK = "https://sandbox.librus.pl/index.php?action=CSCheckKey"
DOWNLOAD = "https://sandbox.librus.pl/index.php?action=CSDownload&singleUseKey=k"
PDF = {"Content-Type": "application/pdf", "Content-Disposition": 'attachment; filename="p.pdf"'}


class _Resp:
    def __init__(self, status=200, headers=None, content=b"PDFDATA", text="", json=None):
        self.status_code = status
        self.headers = headers or {}
        self.content = content
        self.text = text
        self._json = json or {}

    def iter_content(self, chunk_size=65536):
        yield self.content

    def json(self):
        return self._json

    def close(self):
        pass


@pytest.fixture
def client():
    c = LibrusApiClient("user", "pass")
    c._client = MagicMock()
    c._token = "fake"
    with patch.object(c, "_apply_headers"):
        yield c


def _session(client, responses):
    session = client._client._session
    it = iter(responses)
    session.get = MagicMock(side_effect=lambda *a, **k: next(it))
    session.post = MagicMock(side_effect=lambda *a, **k: next(it))
    return session


def _all_calls(session):
    return session.get.call_args_list + session.post.call_args_list


def test_attachment_path_accepts_only_download_path():
    assert attachment_path(GOOD) == GOOD
    assert attachment_path("https://synergia.librus.pl" + GOOD) == GOOD
    assert attachment_path("https://evil.example" + GOOD) is None
    assert attachment_path("https://synergia.librus.pl.evil.example" + GOOD) is None
    assert attachment_path("/wiadomosci/pobierz_zalacznik/1/2/3") is None
    assert attachment_path("/uczen/index") is None
    assert attachment_path("/wiadomosci/pobierz_zalacznik/١/٢") is None  # nie-ASCII cyfry


@pytest.mark.parametrize("url", [
    "https://synergia.librus.pl/x",
    "https://sandbox.librus.pl/index.php?a=1",
    "https://librus.pl/",
    "https://a.librus.pl:443/x",
])
def test_is_librus_url_accepts(url):
    assert _is_librus_url(url)


@pytest.mark.parametrize("url", [
    "https://evil.com\\.librus.pl/x",
    "https://evil.com\\@synergia.librus.pl/x",
    "https://evil.com:443\\@a.librus.pl/",
    "https://user@synergia.librus.pl/x",
    "https://synergia.librus.pl@evil.com/x",
    "https://synergia.librus.pl:8443/x",
    "https://synergia.librus.pl:80/x",
    "http://synergia.librus.pl/x",
    "https://evil.com/.librus.pl",
    "https://notlibrus.pl/x",
    "https://synergia.librus.pl.evil.com/x",
    "https://synergia.librus.pl/x y",
    "https://synergia.librus.pl/x\n",
    "https://syn\tergia.librus.pl/x",
    "//synergia.librus.pl/x",
    "",
])
def test_is_librus_url_rejects(url):
    assert not _is_librus_url(url)


async def test_foreign_url_sends_no_request(hass, client):
    session = _session(client, [])
    assert await client.async_download_attachment("https://evil.example/x") is None
    assert _all_calls(session) == []


async def test_direct_download(hass, client):
    session = _session(client, [_Resp(headers=PDF)])
    result = await client.async_download_attachment(GOOD)
    assert result["filename"] == "p.pdf"
    assert result["content_type"] == "application/pdf"
    assert base64.b64decode(result["data"]) == b"PDFDATA"
    assert session.get.call_args.args[0] == "https://synergia.librus.pl" + GOOD


async def test_full_three_step_flow(hass, client):
    session = _session(client, [
        _Resp(302, {"Location": TRY}),
        _Resp(200, {"Content-Type": "text/html"}, content=b"<html>wait</html>", text="ok"),
        _Resp(200, json={"status": "ready"}),
        _Resp(200, PDF),
    ])
    result = await client.async_download_attachment(GOOD)

    assert result["filename"] == "p.pdf"
    assert base64.b64decode(result["data"]) == b"PDFDATA"
    assert [c.args[0] for c in session.get.call_args_list] == [
        "https://synergia.librus.pl" + GOOD, TRY, DOWNLOAD,
    ]
    assert [c.args[0] for c in session.post.call_args_list] == [CHECK]
    assert session.post.call_args.kwargs["data"] == {"singleUseKey": "k"}
    for c in _all_calls(session):
        assert c.kwargs["allow_redirects"] is False


async def test_first_hop_to_foreign_host_aborted(hass, client, caplog):
    session = _session(client, [_Resp(302, {"Location": "https://evil.example/steal"})])
    assert await client.async_download_attachment(GOOD) is None
    assert session.get.call_count == 1
    assert "evil.example" not in [c.args[0] for c in _all_calls(session)]
    assert "host" in caplog.text


@pytest.mark.parametrize("bad", [
    "https://evil.com\\.librus.pl/x",
    "https://evil.com\\@synergia.librus.pl/x",
    "https://evil.com:443\\@a.librus.pl/",
    "https://user@evil.com/",
])
async def test_parser_differential_locations_never_requested(hass, client, bad):
    session = _session(client, [
        _Resp(302, {"Location": TRY}),
        _Resp(302, {"Location": bad}),
    ])
    assert await client.async_download_attachment(GOOD) is None
    assert bad not in [c.args[0] for c in _all_calls(session)]
    assert session.get.call_count == 2


async def test_redirect_to_foreign_host_in_later_hop_aborted(hass, client):
    session = _session(client, [
        _Resp(302, {"Location": TRY}),
        _Resp(302, {"Location": "https://evil.example/steal"}),
    ])
    assert await client.async_download_attachment(GOOD) is None
    assert [c.args[0] for c in session.get.call_args_list] == [
        "https://synergia.librus.pl" + GOOD, TRY,
    ]


async def test_http_librus_location_upgraded_to_https(hass, client):
    session = _session(client, [
        _Resp(302, {"Location": "http://sandbox.librus.pl/file"}),
        _Resp(200, PDF),
    ])
    result = await client.async_download_attachment(GOOD)
    assert result is not None
    assert session.get.call_args_list[1].args[0] == "https://sandbox.librus.pl/file"


async def test_redirect_budget_includes_first_hop(hass, client):
    hop = lambda n: _Resp(302, {"Location": f"https://sandbox.librus.pl/h{n}"})  # noqa: E731
    session = _session(client, [hop(1), hop(2), hop(3), hop(4), hop(5)])
    assert await client.async_download_attachment(GOOD) is None
    # pierwsze zapytanie + 3 przekierowania (kazde z nich = 1 zapytanie) = 4 GET
    assert session.get.call_count == 4


async def test_307_keeps_method_and_body(hass, client):
    session = _session(client, [
        _Resp(302, {"Location": TRY}),
        _Resp(200, {"Content-Type": "text/html"}, content=b"x", text="ok"),
        _Resp(307, {"Location": "https://sandbox.librus.pl/check2"}),
        _Resp(200, json={"status": "ready"}),
        _Resp(200, PDF),
    ])
    assert await client.async_download_attachment(GOOD) is not None
    assert [c.args[0] for c in session.post.call_args_list] == [
        CHECK, "https://sandbox.librus.pl/check2",
    ]
    assert session.post.call_args_list[1].kwargs["data"] == {"singleUseKey": "k"}


async def test_302_post_becomes_get(hass, client):
    session = _session(client, [
        _Resp(302, {"Location": TRY}),
        _Resp(200, {"Content-Type": "text/html"}, content=b"x", text="ok"),
        _Resp(302, {"Location": "https://sandbox.librus.pl/check2"}),
        _Resp(200, json={"status": "ready"}),
        _Resp(200, PDF),
    ])
    assert await client.async_download_attachment(GOOD) is not None
    assert [c.args[0] for c in session.post.call_args_list] == [CHECK]
    assert "https://sandbox.librus.pl/check2" in [c.args[0] for c in session.get.call_args_list]


async def test_html_attachment_response_fails(hass, client, caplog):
    _session(client, [_Resp(302, {"Location": "https://sandbox.librus.pl/f"}),
                      _Resp(200, {"Content-Type": "text/html; charset=utf-8"},
                            content=b"  \n<!DOCTYPE html><html>login</html>")])
    assert await client.async_download_attachment(GOOD) is None
    assert "HTML" in caplog.text


async def test_text_html_binary_is_accepted(hass, client):
    """PHP domyslnie wysyla text/html — plik bez znacznikow HTML to zalacznik."""
    _session(client, [_Resp(200, {"Content-Type": "text/html"}, content=b"\x89PNG....")])
    # pierwszy hop synergia z HTML-em to wygasla sesja tylko, gdy to strona HTML
    result = await client.async_download_attachment(GOOD)
    assert result is not None


async def test_octet_stream_html_body_is_accepted(hass, client):
    _session(client, [_Resp(200, {"Content-Type": "text/plain"}, content=b"<html>to jest plik .html")])
    assert await client.async_download_attachment(GOOD) is not None


async def test_login_html_on_first_hop_raises_token_error(hass, client):
    _session(client, [_Resp(200, {"Content-Type": "text/html"},
                            content=b"<html><form>login</form></html>")])
    calls = []

    async def fake_retry(label, work):
        try:
            return work(client._client)
        except Exception as exc:  # noqa: BLE001
            calls.append(exc)
            raise

    with patch.object(client, "_with_retry", side_effect=fake_retry):
        await client.async_download_attachment(GOOD)
    assert isinstance(calls[0], TokenError)


async def test_login_redirect_on_first_hop_raises_token_error(hass, client):
    _session(client, [_Resp(302, {"Location": "https://portal.librus.pl/rodzina/login"})])
    calls = []

    async def fake_retry(label, work):
        try:
            return work(client._client)
        except Exception as exc:  # noqa: BLE001
            calls.append(exc)
            raise

    with patch.object(client, "_with_retry", side_effect=fake_retry):
        await client.async_download_attachment(GOOD)
    assert isinstance(calls[0], TokenError)


@pytest.mark.parametrize("resp", [
    _Resp(404, PDF),
    _Resp(500, PDF),
    _Resp(200, PDF, content=b""),
])
async def test_non_2xx_or_empty_body_fails(hass, client, resp):
    _session(client, [resp])
    calls = []

    async def fake_retry(label, work):
        try:
            return work(client._client)
        except Exception as exc:  # noqa: BLE001
            calls.append(exc)
            raise

    with patch.object(client, "_with_retry", side_effect=fake_retry):
        assert await client.async_download_attachment(GOOD) is None
    assert isinstance(calls[0], AttachmentDownloadError)


async def test_size_cap_by_content_length(hass, client):
    big = _Resp(200, {**PDF, "Content-Length": str(26 * 1024 * 1024)})
    big.iter_content = MagicMock(side_effect=AssertionError("must not read the body"))
    session = _session(client, [big])
    assert await client.async_download_attachment(GOOD) is None
    assert session.get.call_args.kwargs["stream"] is True


async def test_size_cap_while_streaming(hass, client):
    big = _Resp(200, PDF)
    big.iter_content = lambda chunk_size=65536: iter([b"x" * (1024 * 1024)] * 30)
    _session(client, [big])
    assert await client.async_download_attachment(GOOD) is None


def test_filename_rfc2231():
    cd = "attachment; filename*=UTF-8''za%C5%82%C4%85cznik%20%C5%BC.pdf"
    assert _attachment_filename(cd, GOOD) == "załącznik ż.pdf"


def test_filename_star_wins_over_plain():
    cd = "attachment; filename=\"fallback.pdf\"; filename*=UTF-8''%C5%BC.pdf"
    assert _attachment_filename(cd, GOOD) == "ż.pdf"
    cd = "attachment; filename*=UTF-8''%C5%BC.pdf; filename=\"fallback.pdf\""
    assert _attachment_filename(cd, GOOD) == "ż.pdf"


def test_filename_rfc2047():
    cd = 'attachment; filename="=?UTF-8?B?xbzDs8WCdy5wZGY=?="'
    assert _attachment_filename(cd, GOOD) == "żółw.pdf"


def test_filename_sanitized():
    assert _attachment_filename('attachment; filename="../../etc/passwd"', GOOD) == "passwd"
    assert _attachment_filename('attachment; filename="..\\..\\x.pdf"', GOOD) == "x.pdf"
    assert _attachment_filename("", GOOD) == "777"
    assert _attachment_filename('attachment; filename="C:evil.exe"', GOOD) == "Cevil.exe"


def test_filename_strips_bidi_and_control():
    cd = "attachment; filename*=UTF-8''a%E2%80%AEfdp.exe%0A"
    assert _attachment_filename(cd, GOOD) == "afdp.exe"


def test_filename_length_cap_keeps_extension():
    name = _attachment_filename(f'attachment; filename="{"a" * 500}.pdf"', GOOD)
    assert len(name) <= 200 and name.endswith(".pdf")


def test_filename_raw_utf8_header():
    raw = 'attachment; filename="żółw.pdf"'.encode("utf-8").decode("latin-1")
    assert _attachment_filename(raw, GOOD) == "żółw.pdf"
