"""Nothing private leaves, and nothing foreign comes in."""

import ssl
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from aiohttp import web
from cryptography import x509
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.serialization import (
    Encoding,
    NoEncryption,
    PrivateFormat,
)
from cryptography.x509.oid import NameOID
from conftest import OWN_LOGGER, SECRET_TITLE, App, Home, dump
from homeassistant.core import ServiceCall
from homeassistant.exceptions import HomeAssistantError

from custom_components.kleiderschrank import api, readings, wardrobe


async def test_redirects_are_not_followed(home: Home, app: App) -> None:
    await home.connect("anna")
    app.answers["suggestion"] = web.Response(
        status=307, headers={"Location": f"{app.origin}/api/ha/other"}
    )
    await home.pass_time("07:00")
    assert "other" not in app.paths("anna")
    assert app.pushed[0][1]["message"].startswith("Heute kein Vorschlag.")


@pytest.mark.parametrize(
    "body",
    [
        b"<html>",
        b"[1]",
        b"\xff\xfe",
        b"[" * 60_000,
        b'{"title": "Titel", "message": "' + b"x" * 70_000 + b'"}',
    ],
)
async def test_answers_that_are_none(home: Home, app: App, body: bytes) -> None:
    await home.connect("anna")
    app.answers["suggestion"] = web.Response(body=body)
    await home.pass_time("07:00")
    # Asked once more, with the same content.
    [first, second] = app.bodies("suggestion")
    assert first == second
    [(_, notification)] = app.pushed
    assert (
        notification["message"]
        == "Heute kein Vorschlag. Die App ist gerade nicht erreichbar."
    )


async def test_answers_are_checked_before_they_are_shown(home: Home, app: App) -> None:
    await home.connect("anna")
    app.answers["suggestion"] = {
        "id": "keine_kennung",
        "title": "{{ states('sensor.waschmaschine') }}",
        "message": "x" * 5000,
        "laundry": {"a": 1},
        "imageUrl": "file:///etc/passwd",
        "url": "https://example.com",
    }
    await home.pass_time("07:00")
    [(_, notification)] = app.pushed
    # Shown as it is: nothing evaluates a text of the app.
    assert notification["title"] == "{{ states('sensor.waschmaschine') }}"
    assert len(notification["message"]) == 1000
    assert notification["data"] == {
        "tag": "kleiderschrank-vorschlag",
        "url": app.origin,
    }


async def test_question_with_a_strange_id_is_not_asked(home: Home, app: App) -> None:
    await home.connect("anna")
    app.answers["washer"] = {
        "ask": True,
        "wash": "x_y",
        "count": 1,
        "message": "Frage?",
    }
    await home.set_state("sensor.waschmaschine", "finished")
    assert len(app.calls) == 1
    assert app.pushed == []


async def test_foreign_buttons_do_nothing(home: Home, app: App) -> None:
    anna, ben = await home.connect("anna"), await home.connect("ben")
    subject = str(uuid.uuid4())
    good = f"KS_WEAR_1700000000000_{anna.entry_id}_{subject}"
    for action in (
        "KS_WEAR_1700000000000_anna_" + subject,  # of the YAML package
        f"KS_WEAR_1700000000000_{uuid.uuid4().hex}_{subject}",
        f"KS_OPEN_1700000000000_{anna.entry_id}_{subject}",
        f"KS_WEAR_heute_{anna.entry_id}_{subject}",
        f"KS_WEAR_1700000000000_{anna.entry_id}_kennung",
        good + "\n",
        good + "_1",
        "x" + good,
        "",
    ):
        await home.tap("anna", action)
    for action in (None, 5, [good]):
        home.hass.bus.async_fire("mobile_app_notification_action", {"action": action})
    home.hass.bus.async_fire("mobile_app_notification_action", {})
    await home.settle()
    assert app.calls == []

    # Ben's phone sends a button of Anna.
    await home.tap("ben", good)
    assert app.calls == app.pushed == []
    await home.tap("anna", good)
    assert app.paths("anna") == ["answer"]
    assert app.paths("ben") == []

    # An automation has no user.
    home.hass.bus.async_fire("mobile_app_notification_action", {"action": good})
    await home.settle()
    assert app.paths("anna") == ["answer", "answer"]
    assert ben.state.name == "LOADED"


async def test_diagnostics(home: Home, app: App) -> None:
    entry = await home.connect("anna", calendars=["calendar.anna", "calendar.arbeit"])
    await home.pass_time("07:00")
    found = await home.request("GET", f"/api/diagnostics/config_entry/{entry.entry_id}")
    assert found["data"] == {
        "forecasts": ["hourly", "daily"],
        "calendars": 2,
        "calendars_disturbed": 0,
        "phone_found": True,
        "morning": "07:00",
        "washer_chosen": True,
        "washer_found": True,
        "last_report": {"status": 200, "hours": 48, "days": 2, "events": 4},
        "last_status": {"context": 200, "suggestion": 200},
    }
    text = dump(found)
    for private in (
        entry.data["token"],
        "ks_",
        SECRET_TITLE,
        app.origin,
        "127.0.0.1",
        "calendar.anna",
        "Anna",
    ):
        assert private not in text


async def test_no_event_carries_token_or_titles(home: Home, app: App) -> None:
    seen: list[Any] = []
    home.hass.bus.async_listen("*", lambda event: seen.append(event.as_dict()))
    entry = await home.connect("anna")
    await home.pass_time("07:00")
    await home.press("button.kleiderschrank_anna_check_connection")
    text = dump(seen)
    assert "notify" in text
    assert "ks_" not in text.replace("tasks_", "")
    assert SECRET_TITLE not in text
    assert entry.data["token"] not in repr(entry.runtime_data) + repr(entry)


async def test_errors_are_logged_without_their_text(
    home: Home, app: App, log: list[str]
) -> None:
    entry = await home.connect("anna", calendars=["calendar.anna", "calendar.arbeit"])
    home.calendars["anna"].fault = ValueError(SECRET_TITLE)
    await home.pass_time("06:30")
    own = [line for line in log if OWN_LOGGER in line and "WARNING" in line]
    assert own == [
        "WARNING custom_components.kleiderschrank calendar.get_events ist fehlgeschlagen: ValueError",
        "WARNING custom_components.kleiderschrank "
        f"{entry.entry_id}: 1 von 2 Kalendern nicht lesbar, es werden keine Termine gesendet",
    ]


async def test_unreachable_app(home: Home) -> None:
    access = {"origin": "http://127.0.0.1:9", "token": "ks_anna_0123456789abcdef"}
    assert await api.call(home.hass, access, "washer", {}) == (0, {})


def certificate(folder: Path) -> ssl.SSLContext:
    """Return a server's side of a certificate that nobody vouches for."""
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "localhost")])
    now = datetime.now(UTC)
    signed = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(1)
        .not_valid_before(now - timedelta(days=1))
        .not_valid_after(now + timedelta(days=1))
        .add_extension(
            x509.SubjectAlternativeName([x509.DNSName("localhost")]), critical=False
        )
        .sign(key, hashes.SHA256())
    )
    path = folder / "server.pem"
    path.write_bytes(
        key.private_bytes(Encoding.PEM, PrivateFormat.PKCS8, NoEncryption())
        + signed.public_bytes(Encoding.PEM)
    )
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(path)
    return context


async def test_unknown_certificate_is_refused(home: Home, tmp_path: Path) -> None:
    received = []

    async def handle(request: web.Request) -> web.Response:
        received.append(request.path)
        return web.json_response({"ok": True})

    server = web.Application()
    server.router.add_post("/{path:.*}", handle)
    runner = web.AppRunner(server, access_log=None)
    await runner.setup()
    site = web.TCPSite(runner, "localhost", 0, ssl_context=certificate(tmp_path))
    await site.start()
    origin = f"https://localhost:{runner.addresses[0][1]}"
    access = {"origin": origin, "token": "ks_anna_0123456789abcdef"}
    assert await api.call(home.hass, access, "washer", {}) == (0, {})
    with pytest.raises(api.PairingError, match="cannot_connect"):
        await api.pair(home.hass, f"{origin}#K7QM-2XRD")
    assert received == []
    await runner.cleanup()


async def test_body_that_is_no_json(home: Home, app: App, log: list[str]) -> None:
    access = {"origin": app.origin, "token": "ks_anna_0123456789abcdef"}
    body = {"title": f"{SECRET_TITLE} \ud83d"}
    assert await api.call(home.hass, access, "context", body) == (0, {})
    assert app.calls == []


async def test_failing_notification_stops_nothing(
    home: Home, app: App, log: list[str]
) -> None:
    await home.connect("anna")

    async def fail(call: ServiceCall) -> None:
        raise HomeAssistantError(f"{SECRET_TITLE} {call.data['message']}")

    home.hass.services.async_register("notify", "mobile_app_iphone_anna", fail)
    await home.press("button.kleiderschrank_anna_send_suggestion")
    own = [line for line in log if OWN_LOGGER in line]
    assert own[-1].endswith("Mitteilung nicht gesendet: HomeAssistantError")


async def test_error_in_a_task_is_logged_without_its_text(
    home: Home, app: App, monkeypatch: pytest.MonkeyPatch, log: list[str]
) -> None:
    entry = await home.connect("anna")

    async def fail(*_: object) -> None:
        raise KeyError(SECRET_TITLE)

    monkeypatch.setattr(readings, "read_weather", fail)
    await home.pass_time("07:00")
    # The suggestion comes all the same.
    assert app.paths("anna") == ["suggestion"]
    assert f"ERROR{OWN_LOGGER}{entry.entry_id}: context abgebrochen: KeyError" in log


async def test_only_a_revoked_token_asks_for_a_new_code(home: Home, app: App) -> None:
    await home.connect("anna")
    for status in (400, 403, 404, 422, 429, 500):
        app.answers["context"] = status
        await home.press("button.kleiderschrank_anna_check_connection")
    flows = home.hass.config_entries.flow
    assert flows.async_progress_by_handler("kleiderschrank") == []


@pytest.mark.parametrize(
    ("address", "is_shown"),
    [
        ("https://example.vercel.app/api/outfit-image/abc", True),
        ("http://example.vercel.app/api/outfit-image/abc", False),
        ("https://example.vercel.app.example.com/abc", False),
        ("https://example.vercel.app@example.com/abc", False),
        ("https://example.vercel.app:8443/abc", False),
        ("https://example.com/abc", False),
        ("https://example.vercel.app/a b", False),
        ("https://example.vercel.app/" + "x" * 2000, False),
        ("file:///etc/passwd", False),
        (None, False),
        (5, False),
    ],
)
def test_picture_only_from_the_app(address: object, is_shown: bool) -> None:
    picture = wardrobe.picture_of(address, "https://example.vercel.app")
    assert picture == (address if is_shown else None)


@pytest.mark.parametrize(
    "command",
    ["TTS", "clear_notification", "command_screen_on", "request_location_update"],
)
async def test_commands_for_the_phone_are_not_passed_on(
    home: Home, app: App, command: str
) -> None:
    await home.connect("anna")
    app.answers["suggestion"] = {**app.notice("Pullover."), "message": command}
    await home.press("button.kleiderschrank_anna_send_suggestion")
    [(_, notification)] = app.pushed
    assert notification["message"].startswith("Heute kein Vorschlag.")

    app.clear()
    app.answers["washer"] = {"ask": True, "wash": app.wash, "message": command}
    await home.set_state("sensor.waschmaschine", "finished")
    assert app.pushed == []


@pytest.mark.parametrize("word", ["Regen", "Pullover", "x" * 5000, "TTS-Test"])
async def test_a_single_word_is_a_text(home: Home, app: App, word: str) -> None:
    await home.connect("anna")
    # A title is never a command.
    app.answers["suggestion"] = {
        **app.notice("Pullover."),
        "title": "clear_notification",
        "message": word,
    }
    await home.press("button.kleiderschrank_anna_send_suggestion")
    [(_, notification)] = app.pushed
    assert notification["title"] == "clear_notification"
    assert notification["message"][:999] == word[:999]


def test_limits() -> None:
    """The other tests shorten them. Together they stay below what the suggestion waits."""
    assert (api.CALL_LIMIT, api.RETRY_AFTER) == (20, 10)
    assert (readings.WEATHER_LIMIT, readings.CALENDAR_LIMIT) == (20, 60)
    assert wardrobe.CONTEXT_LIMIT == 90
