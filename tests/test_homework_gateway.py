"""Testy listy zadan od nauczycieli z gateway API (`HomeWorkAssignments`).

Port logiki i fixture'ow z procaktomasz/LibrusSynergiaHA (MIT), dane fikcyjne.
Pobieramy tylko liste (nigdy `homework_detail`) i slowniki Lessons/Subjects/
Users/Categories, trzymane w kliencie przez 24 h.
"""

from __future__ import annotations

import copy
import time
from datetime import timedelta
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from librus_apix.exceptions import TokenError

from custom_components.librus_apix import LibrusApiClient
from custom_components.librus_apix.homework_merge import GATEWAY_BLOCKED
from custom_components.librus_apix.time_utils import today

API = "https://synergia.librus.pl/gateway/api/2.0/"
JUTRO = (today() + timedelta(days=1)).isoformat()
WCZORAJ = (today() - timedelta(days=1)).isoformat()


def _zadanie(id_, termin, **kw):
    z = {
        "Id": id_, "Topic": f"Temat {id_}", "Text": " Przeczytaj rozdział 3. ",
        "Date": "2026-11-02", "DueDate": f"{termin} 00:00:00",
        "Lesson": {"Id": 7, "Url": API + "Lesson/7"},
        "Category": {"Id": 5, "Url": API + "HomeWorkAssignments/Categories/5"},
        "Teacher": {"Id": 100, "Url": API + "Users/100"},
        "StudentsWhoRead": [], "StudentsWhoMarkedAsDone": [],
    }
    z.update(kw)
    return z


ODPOWIEDZI = {
    "HomeWorkAssignments": {"HomeWorkAssignments": [
        _zadanie(2, JUTRO, StudentsWhoRead=[{"Id": 1}]),
        _zadanie(1, WCZORAJ),
    ]},
    "Lessons": {"Lessons": [{"Id": 7, "Subject": {"Id": 3}}]},
    "Subjects": {"Subjects": [{"Id": 3, "Name": "Geografia"}]},
    "HomeWorkAssignments/Categories": {"Categories": [{"Id": 5, "CategoryName": "Projekt"}]},
    "Users": {"Users": [{"Id": 100, "FirstName": "Anna", "LastName": "Kowalska"}]},
}


def _lib(odpowiedzi, kod=200):
    lib = MagicMock()
    lib.refresh_oauth.return_value = "oauth"

    def get(url):
        assert url.startswith(API)
        klucz = url.split("/2.0/", 1)[1]
        resp = MagicMock(status_code=kod)
        body = odpowiedzi.get(klucz, {})
        if isinstance(body, Exception):
            resp.json.side_effect = body
        else:
            resp.json.return_value = copy.deepcopy(body)
        return resp

    lib.get.side_effect = get
    return lib


@pytest.fixture
def make_client():
    patchers = []

    def _make(odpowiedzi, kod=200):
        c = LibrusApiClient("user", "pass", humanize=False)
        c._client = _lib(odpowiedzi, kod)
        c._token = "t"
        p = patch.object(c, "_apply_headers")
        p.start()
        patchers.append(p)
        return c

    yield _make
    for p in patchers:
        p.stop()


def _urls(client):
    return [c.args[0].split("/2.0/", 1)[1] for c in client._client.get.call_args_list]


async def test_maps_assignments_with_dictionaries(hass, make_client):
    client = make_client(ODPOWIEDZI)
    items = await client.async_get_homework_assignments()

    by_id = {i["id"]: i for i in items}
    assert set(by_id) == {"1", "2"}
    item = by_id["2"]
    assert item["subject"] == "Geografia"
    assert item["category"] == "Projekt"
    assert item["teacher"] == "Anna Kowalska"
    assert item["topic"] == "Temat 2"
    assert item["content"] == "Przeczytaj rozdział 3."
    assert item["due_date"] == JUTRO
    assert item["task_date"] == "2026-11-02"
    assert item["read"] is True and by_id["1"]["read"] is False
    client._client.refresh_oauth.assert_called_once()


async def test_ids_normalized_to_str_int(hass, make_client):
    odp = copy.deepcopy(ODPOWIEDZI)
    odp["HomeWorkAssignments"]["HomeWorkAssignments"] = [_zadanie("0042", JUTRO)]
    items = await make_client(odp).async_get_homework_assignments()
    assert items[0]["id"] == "42"


async def test_dictionaries_cached_for_24h(hass, make_client):
    client = make_client(ODPOWIEDZI)
    await client.async_get_homework_assignments()
    first = _urls(client)
    assert sorted(first) == sorted([
        "HomeWorkAssignments", "Lessons", "Subjects",
        "HomeWorkAssignments/Categories", "Users",
    ])

    client._client.get.reset_mock()
    await client.async_get_homework_assignments()
    assert _urls(client) == ["HomeWorkAssignments"]  # bez slownikow

    # Po dobie slowniki pobieramy ponownie.
    client._client.get.reset_mock()
    with patch("custom_components.librus_apix.time.monotonic",
               return_value=time.monotonic() + 24 * 3600 + 5):
        await client.async_get_homework_assignments()
    assert sorted(_urls(client)) == sorted(first)


async def test_empty_list_needs_no_dictionaries(hass, make_client):
    odp = {"HomeWorkAssignments": {"HomeWorkAssignments": []}}
    client = make_client(odp)
    assert await client.async_get_homework_assignments() == []
    assert _urls(client) == ["HomeWorkAssignments"]


async def test_failed_dictionary_is_remembered_for_6h(hass, make_client):
    odp = copy.deepcopy(ODPOWIEDZI)
    odp["Users"] = ValueError("not json")
    client = make_client(odp)
    items = await client.async_get_homework_assignments()
    assert items[0]["teacher"] == ""  # reszta mapuje sie mimo braku Users

    client._client.get.reset_mock()
    await client.async_get_homework_assignments()
    assert _urls(client) == ["HomeWorkAssignments"]  # porazka pamietana, brak ponowienia

    client._client.get.reset_mock()
    with patch("custom_components.librus_apix.time.monotonic",
               return_value=time.monotonic() + 6 * 3600 + 5):
        await client.async_get_homework_assignments()
    assert _urls(client) == ["HomeWorkAssignments", "Users"]


async def test_dictionary_http_error_counts_as_failure(hass, make_client):
    client = make_client(ODPOWIEDZI)
    real = client._client.get.side_effect

    def get(url):
        resp = real(url)
        if url.endswith("/Subjects"):
            resp.status_code = 500
        return resp

    client._client.get.side_effect = get
    items = await client.async_get_homework_assignments()
    assert items[0]["subject"] == ""
    assert "Subjects" not in [k for k, v in client._hw_dicts.items() if not v[2]]


async def test_missing_id_refreshes_dictionary_at_most_every_6h(hass, make_client):
    odp = copy.deepcopy(ODPOWIEDZI)
    client = make_client(odp)
    await client.async_get_homework_assignments()

    # Nowa kategoria (id 6) w zadaniu, ktorej nie ma jeszcze w slowniku.
    odp["HomeWorkAssignments"]["HomeWorkAssignments"].append(
        _zadanie(3, JUTRO, Category={"Id": 6})
    )
    odp["HomeWorkAssignments/Categories"]["Categories"].append(
        {"Id": 6, "CategoryName": "Referat"}
    )
    client._client.get.reset_mock()
    client._client.get.side_effect = _lib(odp).get.side_effect
    items = await client.async_get_homework_assignments()
    assert _urls(client) == ["HomeWorkAssignments"]  # < 6 h: bez ponowienia
    assert {i["id"]: i for i in items}["3"]["category"] == ""

    client._client.get.reset_mock()
    with patch("custom_components.librus_apix.time.monotonic",
               return_value=time.monotonic() + 6 * 3600 + 5):
        items = await client.async_get_homework_assignments()
    assert sorted(_urls(client)) == ["HomeWorkAssignments", "HomeWorkAssignments/Categories"]
    assert {i["id"]: i for i in items}["3"]["category"] == "Referat"


async def test_existing_session_401_blocks_without_relogin(hass, make_client):
    """Konto rodzica: 401 na liscie przy dzialajacej sesji = brak modulu, nie
    wygasniecie sesji — bez resetu logowania i bez ponownego logowania."""
    client = make_client({}, kod=401)
    old = client._client
    client.async_authenticate = AsyncMock()
    with patch.object(client, "_reset_auth") as reset:
        assert await client.async_get_homework_assignments() is GATEWAY_BLOCKED
    reset.assert_not_called()
    client.async_authenticate.assert_not_called()
    assert client._client is old and client._token == "t"
    assert "homework_assignments" in client._no_access


async def test_existing_session_403_and_access_code_block_without_reset(hass, make_client):
    for client in (
        make_client({}, kod=403),
        make_client({"HomeWorkAssignments": {"Code": "AccessDenied"}}),
    ):
        with patch.object(client, "_reset_auth") as reset:
            assert await client.async_get_homework_assignments() is GATEWAY_BLOCKED
        reset.assert_not_called()


async def test_repeated_block_lasts_a_day(hass, make_client):
    client = make_client({}, kod=401)
    await client.async_get_homework_assignments()
    assert 3590 < client._no_access["homework_assignments"] - time.monotonic() <= 3600
    client._no_access["homework_assignments"] = time.monotonic() - 1  # wygasla
    await client.async_get_homework_assignments()
    assert 86390 < client._no_access["homework_assignments"] - time.monotonic() <= 86400


async def test_oauth_refresh_401_keeps_token_error_path(hass):
    """401 z samego refresh_oauth: zwykla sciezka TokenError (po swiezym logowaniu
    z dzialajaca sonda = blokada modulu)."""
    from librus_apix.exceptions import AuthorizationError

    lib = _lib({})
    lib.refresh_oauth.side_effect = AuthorizationError("x")
    lib._session.last_status = 401
    api = LibrusApiClient("user", "pass", humanize=False)
    _fresh_login(api, lib)
    with patch.object(api, "_apply_headers"), patch(
        "custom_components.librus_apix._token_still_valid", return_value=True
    ):
        assert await api.async_get_homework_assignments() is GATEWAY_BLOCKED


def _fresh_login(api, lib):
    async def _login():
        api._client = lib
        api._token = "t"
        return True

    api.async_authenticate = AsyncMock(side_effect=_login)


async def test_401_after_fresh_login_blocks_module(hass):
    api = LibrusApiClient("user", "pass", humanize=False)
    _fresh_login(api, _lib({}, kod=401))
    with patch.object(api, "_apply_headers"), patch(
        "custom_components.librus_apix._token_still_valid", return_value=True
    ):
        assert await api.async_get_homework_assignments() is GATEWAY_BLOCKED
        assert "homework_assignments" in api._no_access
        # Aktywna blokada: sentinel bez zapytania.
        api._client.get.reset_mock()
        assert await api.async_get_homework_assignments() is GATEWAY_BLOCKED
        api._client.get.assert_not_called()


async def test_403_blocks_module(hass):
    api = LibrusApiClient("user", "pass", humanize=False)
    _fresh_login(api, _lib({}, kod=403))
    with patch.object(api, "_apply_headers"), patch(
        "custom_components.librus_apix._token_still_valid", return_value=True
    ):
        assert await api.async_get_homework_assignments() is GATEWAY_BLOCKED
    assert "homework_assignments" in api._no_access


async def test_access_error_code_in_json_blocks_module(hass):
    api = LibrusApiClient("user", "pass", humanize=False)
    _fresh_login(api, _lib({"HomeWorkAssignments": {"Status": "Error", "Code": "AccessDenied"}}))
    with patch.object(api, "_apply_headers"), patch(
        "custom_components.librus_apix._token_still_valid", return_value=True
    ):
        assert await api.async_get_homework_assignments() is GATEWAY_BLOCKED
    assert "homework_assignments" in api._no_access


async def test_500_gives_none_without_block(hass, make_client):
    client = make_client({}, kod=500)
    assert await client.async_get_homework_assignments() is None
    assert "homework_assignments" not in client._no_access
    assert client._token == "t"  # bez resetu logowania


@pytest.mark.parametrize("body", [{"Status": "Error"}, ValueError("not json")])
async def test_missing_field_or_bad_json_gives_none_without_block(hass, make_client, body):
    client = make_client({"HomeWorkAssignments": body})
    assert await client.async_get_homework_assignments() is None
    assert "homework_assignments" not in client._no_access
    assert client._token == "t"


# ---------------------------------------------------------------------------
# merge_homework (czysta funkcja)
# ---------------------------------------------------------------------------

from datetime import date  # noqa: E402

from custom_components.librus_apix.homework_merge import (  # noqa: E402
    merge_homework,
    normalize_homework_id,
)

TODAY = date(2026, 11, 10)


def _html(href, due="2026-11-12", **kw):
    h = {
        "subject": "Geografia", "topic": "Temat HTML", "category": "Projekt",
        "teacher": "Anna Kowalska", "task_date": "2026-11-02", "due_date": due,
        "due_date_raw": f"{due} czwartek", "href": href,
    }
    h.update(kw)
    return h


def _gw(id_, due="2026-11-12", **kw):
    g = {
        "id": id_, "topic": "Temat GW", "content": f"Tresc {id_}", "subject": "Geografia",
        "category": "Projekt", "teacher": "Anna Kowalska", "task_date": "2026-11-02",
        "due_date": due, "read": True,
    }
    g.update(kw)
    return g


def test_normalize_homework_id():
    assert normalize_homework_id("0042") == "42"
    assert normalize_homework_id(42) == "42"
    assert normalize_homework_id(" 7 ") == "7"
    assert normalize_homework_id("") is None
    assert normalize_homework_id(None) is None
    assert normalize_homework_id("abc") is None


def test_matched_gateway_only_and_html_only():
    html = [_html("0100"), _html("200")]
    gateway = [_gw("100", read=False), _gw("300", due="2026-11-20"), _gw("999", due="2026-12-31")]
    merged, stats = merge_homework(html, gateway, TODAY)

    by_id = {h["id"]: h for h in merged}
    assert set(by_id) == {"100", "200", "300"}  # 999 poza oknem: pomijane
    assert by_id["100"]["content"] == "Tresc 100"
    assert by_id["100"]["source"] == "gateway"
    assert by_id["100"]["topic"] == "Temat HTML"  # pola HTML bez zmian
    assert by_id["200"]["source"] == "html" and "content" not in by_id["200"]
    gw_only = by_id["300"]
    assert gw_only["source"] == "gateway" and gw_only["content"] == "Tresc 300"
    assert (gw_only["subject"], gw_only["teacher"], gw_only["category"]) == (
        "Geografia", "Anna Kowalska", "Projekt")
    assert gw_only["topic"] == "Temat GW" and gw_only["due_date"] == "2026-11-20"
    assert stats == {"matched": 1, "gateway_only": 1, "html_only": 1, "unread": 1, "aligned": True}


def test_window_filter_edges():
    gateway = [
        _gw("100"),  # para z HTML: id sa zgodne
        _gw("1", due="2026-11-09"),  # wczoraj
        _gw("2", due="2026-11-10"),  # dzis
        _gw("3", due="2026-12-10"),  # +30
        _gw("4", due="2026-12-11"),  # +31
        _gw("5", due=None),
    ]
    merged, stats = merge_homework([_html("100", due="2026-11-12")], gateway, TODAY)
    assert sorted(h["id"] for h in merged) == ["100", "2", "3"]
    assert stats["gateway_only"] == 2


def test_gateway_none_keeps_previous_content_and_gateway_only():
    previous, _ = merge_homework(
        [_html("100")], [_gw("100"), _gw("300", due="2026-11-20")], TODAY
    )
    merged, stats = merge_homework([_html("100"), _html("200")], None, TODAY, previous)

    by_id = {h["id"]: h for h in merged}
    assert by_id["100"]["content"] == "Tresc 100" and by_id["100"]["source"] == "gateway"
    assert by_id["200"]["source"] == "html"
    assert by_id["300"]["content"] == "Tresc 300"  # nie znika na czas awarii
    assert stats is None


def test_gateway_none_drops_previous_gateway_only_outside_window():
    previous, _ = merge_homework(
        [_html("100")], [_gw("100"), _gw("300", due="2026-11-20")], TODAY
    )
    merged, _ = merge_homework([], None, date(2026, 11, 25), previous)
    assert merged == []


def test_empty_gateway_means_html_only_without_content():
    merged, stats = merge_homework([_html("100")], [], TODAY)
    assert merged[0]["source"] == "html" and "content" not in merged[0]
    assert stats == {"matched": 0, "gateway_only": 0, "html_only": 1, "unread": 0, "aligned": True}


def test_html_item_without_readable_id_stays_html_only():
    merged, _ = merge_homework([_html("")], [_gw("100")], TODAY)
    assert len(merged) == 1  # id-ki niezgodne: gateway-only nie dubluje listy
    assert merged[0]["source"] == "html" and "id" not in merged[0]


def test_misaligned_ids_do_not_duplicate_everything():
    merged, stats = merge_homework([_html("555")], [_gw("100")], TODAY)
    assert [h["href"] for h in merged] == ["555"]
    assert merged[0]["source"] == "html"
    assert stats["aligned"] is False and stats["matched"] == 0 and stats["gateway_only"] == 0


def test_empty_html_adds_gateway_only_when_previous_cycle_matched():
    previous, _ = merge_homework([_html("100")], [_gw("100")], TODAY)
    merged, stats = merge_homework([], [_gw("100"), _gw("300", due="2026-11-20")], TODAY, previous)
    assert [h["id"] for h in merged] == ["100", "300"] or [h["id"] for h in merged] == ["300", "100"]
    assert stats["aligned"] is True


def test_empty_html_without_earlier_match_drops_gateway_only():
    merged, stats = merge_homework([], [_gw("300")], TODAY, None)
    assert merged == [] and stats["aligned"] is False


def test_gateway_only_skipped_when_html_has_same_due_and_subject_or_topic():
    html = [_html("100", due="2026-11-12", subject="Geografia", topic="Rzeki")]
    gateway = [
        _gw("100"),
        _gw("201", due="2026-11-12", subject="Geografia", topic="Inne"),   # (due, subject)
        _gw("202", due="2026-11-12", subject="Historia", topic="Rzeki"),   # (due, topic)
        _gw("203", due="2026-11-12", subject="Historia", topic="Wojny"),   # prawdziwe gateway-only
    ]
    merged, stats = merge_homework(html, gateway, TODAY)
    assert sorted(h["id"] for h in merged) == ["100", "203"]
    assert stats["gateway_only"] == 1


def test_gateway_only_items_are_flagged_and_carried_only_if_gateway_only():
    previous, _ = merge_homework(
        [_html("100")], [_gw("100"), _gw("300", due="2026-11-20")], TODAY
    )
    flags = {h["id"]: h.get("gateway_only", False) for h in previous}
    assert flags == {"100": False, "300": True}
    # Pozycja HTML, ktora zniknela z HTML (np. po terminie/usunieta), nie jest "duchem".
    merged, _ = merge_homework([_html("200")], None, TODAY, previous)
    assert sorted(h["id"] for h in merged) == ["200", "300"]


def test_duplicate_gateway_ids_counted_once():
    gateway = [_gw("100"), _gw("300", due="2026-11-20"), _gw("300", due="2026-11-20", read=False)]
    merged, stats = merge_homework([_html("100")], gateway, TODAY)
    assert [h["id"] for h in merged if h["id"] == "300"] == ["300"]
    assert stats["gateway_only"] == 1
