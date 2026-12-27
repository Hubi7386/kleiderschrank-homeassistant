"""The dialogs, sent over HTTP like the frontend does."""

import asyncio
from typing import Any

import pytest
from conftest import App, Home, dump
from homeassistant.components.weather import WeatherEntityFeature

from custom_components.kleiderschrank.api import PairingError, pair, parse_code

ENTRY = "/api/config/config_entries/entry"


async def start(home: Home) -> Any:
    return await home.flow(None, {"handler": "kleiderschrank"})


@pytest.mark.parametrize(
    ("text", "origin"),
    [
        ("https://example.vercel.app#K7QM-2XRD", "https://example.vercel.app"),
        ("  https://example.vercel.app/#K7QM2XRD\n", "https://example.vercel.app"),
        (
            "https://example.vercel.app:8443#K7QM-2XRD",
            "https://example.vercel.app:8443",
        ),
        ("http://localhost:3000#K7QM-2XRD", "http://localhost:3000"),
        ("http://127.0.0.1:3000#K7QM-2XRD", "http://127.0.0.1:3000"),
    ],
)
def test_code_with_address(text: str, origin: str) -> None:
    assert parse_code(text) == (origin, "K7QM2XRD")


@pytest.mark.parametrize(
    "text",
    [
        "",
        "K7QM-2XRD",
        "https://example.vercel.app",
        "https://example.vercel.app#",
        "https://example.vercel.app#K7QM-2XR",
        "https://example.vercel.app#K7QM-2XRD#K7QM-2XRD",
        "http://example.vercel.app#K7QM-2XRD",
        "http://localhost.example.com#K7QM-2XRD",
        "ftp://localhost#K7QM-2XRD",
        "https://anna:geheim@example.vercel.app#K7QM-2XRD",
        "https://example.vercel.app/weg#K7QM-2XRD",
        "https://example.vercel.app/?a=b#K7QM-2XRD",
        "https://#K7QM-2XRD",
        "//example.vercel.app#K7QM-2XRD",
        "https://example.vercel.app:port#K7QM-2XRD",
    ],
)
def test_text_that_is_no_code(text: str) -> None:
    with pytest.raises(PairingError, match="invalid_format"):
        parse_code(text)


async def test_wrong_code_and_then_the_right_one(home: Home, app: App) -> None:
    step = await start(home)
    step = await home.flow(step, {"code": "K7QM-2XRD"})
    assert step["errors"] == {"base": "invalid_format"}
    assert app.calls == []
    step = await home.flow(step, {"code": f"{app.origin}#AAAA-AAAA"})
    assert (step["step_id"], step["errors"]) == ("user", {"base": "invalid_code"})
    step = await home.flow(step, {"code": f"{app.origin}#K7QM-2XRD"})
    assert step["step_id"] == "devices"
    assert app.calls[-1] == (None, "pair", {"code": "K7QM2XRD"})


@pytest.mark.parametrize(
    ("answer", "error"),
    [
        (429, "too_many_attempts"),
        (500, "cannot_connect"),
        (403, "refused"),
        (404, "not_the_app"),
        (
            {"token": "ks_anna_0123456789abcdef", "person": "id-anna", "name": " \n "},
            "not_the_app",
        ),
        (
            {"token": "ks_anna_0123456789abcdef", "person": "id-anna", "name": "A\0b"},
            "not_the_app",
        ),
        ({"token": "ks_anna", "person": "id-anna", "name": "Anna"}, "not_the_app"),
        (
            {
                "token": "ks_anna_0123456789abcdef\r\nX: y",
                "person": "id-anna",
                "name": "Anna",
            },
            "not_the_app",
        ),
        (
            {"token": "ks_anna_0123456789abcdef", "person": 5, "name": "Anna"},
            "not_the_app",
        ),
        (
            {"token": "ks_anna_0123456789abcdef", "person": "id-anna", "name": ""},
            "not_the_app",
        ),
    ],
)
async def test_other_answers_to_a_code(
    home: Home, app: App, answer: object, error: str
) -> None:
    app.answers["pair"] = answer
    step = await home.flow(await start(home), {"code": f"{app.origin}#K7QM-2XRD"})
    assert step["errors"] == {"base": error}
    # A code works only once, so that a call is never repeated.
    assert len(app.calls) == 1


async def test_entry(home: Home, app: App) -> None:
    entry = await home.connect("anna")
    assert (entry.title, entry.unique_id) == ("Anna", "id-anna")
    assert entry.data.keys() == {"origin", "token"}
    assert entry.data["origin"] == app.origin
    assert dict(entry.options) == home.devices("anna") | {"washer_done": "finished"}
    # What the frontend gets to see
    shown = dump(await home.request("GET", ENTRY)) + dump(home.hass.states.async_all())
    assert "Anna" in shown
    assert "ks_" not in shown


async def test_devices_are_checked_at_once(home: Home, app: App) -> None:
    step = await home.flow(await start(home), {"code": f"{app.origin}#K7QM-2XRD"})
    home.weather._attr_supported_features = WeatherEntityFeature.FORECAST_TWICE_DAILY
    home.weather.async_write_ha_state()
    step = await home.flow(step, home.devices("anna"))
    assert step["errors"] == {"weather": "no_forecast"}

    step = await home.flow(
        step, home.devices("anna", weather="weather.fehlt", phone="fehlt")
    )
    assert step["errors"] == {
        "weather": "weather_unavailable",
        "phone": "no_notifications",
    }

    # Daily values alone are enough.
    home.weather._attr_supported_features = WeatherEntityFeature.FORECAST_DAILY
    home.weather.async_write_ha_state()
    step = await home.flow(step, home.devices("anna"))
    assert step["step_id"] == "washer"
    [field] = step["data_schema"]
    assert field["selector"]["state"]["entity_id"] == "sensor.waschmaschine"
    step = await home.flow(step, {"washer_done": "unavailable"})
    assert step["errors"] == {"washer_done": "no_state"}
    step = await home.flow(step, {"washer_done": "finished"})
    assert step["type"] == "create_entry"


async def test_second_person_gets_what_the_household_shares(
    home: Home, app: App
) -> None:
    await home.connect("anna")
    step = await home.flow(await start(home), {"code": f"{app.origin}#B4NT-W9YH"})
    suggested = {
        field["name"]: field.get("description", {}).get("suggested_value")
        for field in step["data_schema"]
    }
    assert suggested == {
        "weather": "weather.zuhause",
        "calendars": None,
        "phone": None,
        "morning": None,
        "washer": "sensor.waschmaschine",
    }
    step = await home.flow(step, home.devices("ben"))
    assert step["data_schema"][0]["description"] == {"suggested_value": "finished"}


async def test_same_person_again_renews_the_connection(home: Home, app: App) -> None:
    entry = await home.connect("anna")
    old = entry.data["token"]
    app.codes["NEUA2345"] = "anna"
    step = await home.flow(await start(home), {"code": f"{app.origin}#NEUA-2345"})
    assert (step["type"], step["reason"]) == ("abort", "already_configured")
    assert entry.data["token"] != old
    assert len(home.hass.config_entries.async_entries("kleiderschrank")) == 1


async def test_dialog_left_open_does_not_block_a_new_one(home: Home, app: App) -> None:
    app.codes["NEUA2345"] = "anna"
    await home.flow(await start(home), {"code": f"{app.origin}#NEUA-2345"})
    assert (await home.connect("anna")).title == "Anna"


async def test_change_the_devices(home: Home, app: App) -> None:
    entry = await home.connect("anna")
    token = entry.data["token"]
    step = await home.flow(
        None, {"handler": "kleiderschrank", "entry_id": entry.entry_id}
    )
    assert step["step_id"] == "devices"
    suggested = {
        f["name"]: f.get("description", {}).get("suggested_value")
        for f in step["data_schema"]
    }
    assert suggested == home.devices("anna")
    step = await home.flow(
        step, home.devices("anna", morning="06:45:00", calendars=None, washer=None)
    )
    assert step["reason"] == "reconfigure_successful"
    assert dict(entry.options) == home.devices(
        "anna", morning="06:45:00", calendars=None, washer=None
    )
    assert entry.data["token"] == token

    app.clear()
    await home.pass_time("06:45")
    assert app.paths("anna") == ["context", "context", "suggestion"]
    await home.pass_time("07:00")
    assert app.paths("anna")[3:] == ["context"]


async def test_revoked_token_asks_for_a_new_code(home: Home, app: App) -> None:
    await home.connect("anna")
    app.tokens.clear()
    await home.pass_time("07:00")
    [step] = home.hass.config_entries.flow.async_progress_by_handler("kleiderschrank")
    assert step["context"]["source"] == "reauth"
    assert (
        app.pushed[-1][1]["message"]
        == "Heute kein Vorschlag. Die App meldet Fehler 401."
    )

    app.codes |= {"NEUA2345": "anna", "NEUA6789": "anna"}
    step = await home.request(
        "GET", f"/api/config/config_entries/flow/{step['flow_id']}"
    )
    assert step["step_id"] == "reauth_confirm"
    step = await home.flow(step, {"code": f"{app.origin}#AAAA-AAAA"})
    assert step["errors"] == {"base": "invalid_code"}
    step = await home.flow(step, {"code": f"{app.origin}#NEUA-2345"})
    assert (step["type"], step["reason"]) == ("abort", "reauth_successful")
    app.clear()
    await home.pass_time("07:30")
    assert app.paths("anna") == ["context"]


async def test_code_of_someone_else_does_not_renew(home: Home, app: App) -> None:
    entry = await home.connect("anna")
    before = dict(entry.data)
    entry.async_start_reauth(home.hass)
    await home.settle()
    [step] = home.hass.config_entries.flow.async_progress_by_handler("kleiderschrank")
    step = await home.flow(step, {"code": f"{app.origin}#B4NT-W9YH"})
    assert (step["type"], step["reason"]) == ("abort", "wrong_person")
    assert dict(entry.data) == before


async def test_slow_app_during_pairing(home: Home, app: App) -> None:
    app.hold[None] = asyncio.Event()  # type: ignore[index]
    step = await home.flow(await start(home), {"code": f"{app.origin}#K7QM-2XRD"})
    assert step["errors"] == {"base": "cannot_connect"}


async def test_display_name_is_one_short_line(home: Home, app: App) -> None:
    app.answers["pair"] = {
        "token": "ks_anna_0123456789abcdef",
        "person": "id-anna",
        "name": "  Anna\n\n# Maria " + "x" * 100,
    }
    pairing = await pair(home.hass, f"{app.origin}#K7QM-2XRD")
    assert pairing.name == "Anna # Maria " + "x" * 47
