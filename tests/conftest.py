"""A real Home Assistant with one phone per person, a stand-in for the app, and a clock."""

import asyncio
import json
import logging
import re
import socket
import sys
import time
import uuid
from collections.abc import AsyncIterator, Callable, Iterator
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import aiohttp
import pytest
from aiohttp import web
from homeassistant import bootstrap, loader
from homeassistant.components.calendar import CalendarEntity, CalendarEvent
from homeassistant.components.calendar.const import DATA_COMPONENT as CALENDAR
from homeassistant.components.weather import WeatherEntity, WeatherEntityFeature
from homeassistant.components.weather.const import DATA_COMPONENT as WEATHER
from homeassistant.config_entries import ConfigEntries
from homeassistant.core import HomeAssistant, ServiceCall, SupportsResponse
from homeassistant.core_config import async_process_ha_core_config
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import event as event_helper
from homeassistant.setup import async_setup_component
from homeassistant.util import dt as dt_util

REPOSITORY = Path(__file__).parent.parent
sys.path.insert(0, str(REPOSITORY))

from custom_components.kleiderschrank import api, readings, wardrobe  # noqa: E402

SECRET_TITLE = "Zahnarzt Dr. Geheim"
# A second after the full minute, because Home Assistant spreads its timers within the first one.
OWN_LOGGER = " custom_components.kleiderschrank "
START = "2026-12-23T06:10:01"


class App:
    """Answers like the app and refuses what the app would refuse."""

    def __init__(self) -> None:
        self.origin = ""
        self.codes = {"K7QM2XRD": "anna", "B4NTW9YH": "ben"}
        self.tokens: dict[str, str] = {}  # token -> person
        self.calls: list[tuple[str | None, str, dict[str, Any]]] = []
        self.pushed: list[tuple[str, dict[str, Any]]] = []  # phone, notification
        self.answers: dict[str, Any] = {}  # path -> instead of the usual answer
        self.hold: dict[
            str | None, asyncio.Event
        ] = {}  # person or path -> no answer before that
        self.wash = str(uuid.uuid4())

    async def handle(self, request: web.Request) -> web.StreamResponse:
        path, body = request.path, await request.json()
        if path.startswith("/push/"):
            self.pushed.append((path.removeprefix("/push/"), body))
            return web.json_response({}, status=201)
        path = path.removeprefix("/api/ha/")
        person = self.tokens.get(
            request.headers.get("Authorization", "").removeprefix("Bearer ")
        )
        self.calls.append((person, path, body))
        for held in (person, path):
            if held in self.hold:
                await self.hold[held].wait()
        if (answer := self.answers.get(path)) is not None:
            if isinstance(answer, web.Response):
                return web.Response(
                    status=answer.status, headers=answer.headers, body=answer.body
                )
            if isinstance(answer, int):
                return web.json_response({"error": "x"}, status=answer)
            return web.json_response(answer)
        if path == "pair":
            assert "Authorization" not in request.headers
            if (person := self.codes.pop(body["code"], None)) is None:
                return web.json_response(
                    {"error": "Dieser Code gilt nicht."}, status=401
                )
            token = f"ks_{person}_{uuid.uuid4().hex}"
            self.tokens[token] = person
            return web.json_response(
                {"token": token, "person": f"id-{person}", "name": person.title()}
            )
        if person is None:
            return web.json_response({"error": "Token ungültig"}, status=401)
        return web.json_response(getattr(self, f"_{path.replace('/', '_')}")(body))

    def _context(self, body: dict[str, Any]) -> dict[str, Any]:
        assert 8 <= len(body["key"]) <= 100
        assert body.keys() <= {"key", "weather", "events"}
        instant = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(\.\d+)?(Z|[+-]\d\d:\d\d)")
        if weather := body.get("weather"):
            assert weather["unit"] in ("C", "F")
            assert all(instant.fullmatch(hour["at"]) for hour in weather["hours"])
            for value in (*weather["hours"], *weather["days"]):
                assert value["rainChance"] is None or 0 <= value["rainChance"] <= 100
        for event in body.get("events", []):
            pattern = re.compile(r"\d{4}-\d\d-\d\d") if event["allDay"] else instant
            assert pattern.fullmatch(event["start"]) and pattern.fullmatch(event["end"])
            assert len(event["title"]) <= 200
        return {"ok": True}

    def _suggestion(self, body: dict[str, Any]) -> dict[str, Any]:
        assert body == {"key": body["key"], "day": "today"}
        return self.notice("Pullover, Jeans.")

    def _answer(self, body: dict[str, Any]) -> dict[str, Any]:
        assert body.keys() == {"key", "suggestionId", "action"}
        if body["action"] == "wear":
            return {**self.notice("Eingetragen."), "state": "worn", "imageUrl": None}
        return {**self.notice("Hemd, Jeans."), "state": "next"}

    def _washer(self, body: dict[str, Any]) -> dict[str, Any]:
        if "wash" in body:
            assert body.keys() == {"key", "wash", "confirm"}
            return {"ok": True, "count": 2, "message": "2 Teile trocknen jetzt."}
        assert body == {"key": body["key"], "event": "done"}
        return {
            "ask": True,
            "wash": self.wash,
            "count": 2,
            "message": "War das der Wäschekorb?",
        }

    def _basket(self, body: dict[str, Any]) -> dict[str, Any]:
        assert body.keys() == {
            *("key", "tags", "seen", "arrivals", "near", "complete", "learning"),
            *("trouble", "heardAt"),
        }
        assert 8 <= len(body["key"]) <= 100
        stays = [*body["arrivals"], *body["near"]]
        for tag in (*body["tags"], *body["seen"], *(stay["tag"] for stay in stays)):
            assert re.fullmatch("(?:[0-9A-F]{4}){1,31}", tag)
        there = {stay["tag"] for stay in body["arrivals"] if not stay["leftAt"]}
        assert there <= {*body["tags"]}
        assert body["trouble"] in (None, "silent", "region", "command")
        for at in (
            body["heardAt"],
            *(stay["beganAt"] for stay in body["arrivals"]),
            *(stay["cameAt"] for stay in body["near"]),
            *(stay["leftAt"] for stay in body["arrivals"] if stay["leftAt"]),
        ):
            assert datetime.fromisoformat(at).tzinfo
        return {"ok": True, "state": None, "seconds": 0}

    def notice(self, message: str) -> dict[str, Any]:
        return {
            "id": str(uuid.uuid4()),
            "day": "2026-12-23",
            "title": "2 bis 7 Grad, trocken",
            "message": message,
            "imageUrl": f"{self.origin}/api/outfit-image/abc",
        }

    def paths(self, person: str) -> list[str]:
        return [path for who, path, _ in self.calls if who == person]

    def bodies(self, path: str) -> list[dict[str, Any]]:
        return [body for _, where, body in self.calls if where == path]

    def clear(self) -> None:
        self.calls.clear()
        self.pushed.clear()


class Weather(WeatherEntity):
    """Hourly and daily forecast from midnight of today on."""

    _attr_native_temperature_unit = "°C"
    _attr_native_precipitation_unit = "mm"
    _attr_condition = "sunny"
    _attr_supported_features = (
        WeatherEntityFeature.FORECAST_HOURLY | WeatherEntityFeature.FORECAST_DAILY
    )

    def __init__(self, name: str) -> None:
        self.entity_id = f"weather.{name}"
        self.rain = 0.123
        self.hangs = False

    async def async_forecast_hourly(self) -> list[dict[str, Any]]:
        if self.hangs:
            await asyncio.Event().wait()
        start = dt_util.start_of_local_day()
        return [
            {
                "datetime": dt_util.as_utc(start + timedelta(hours=hour)).isoformat(),
                "native_temperature": 2.5,
                "precipitation_probability": 40,
                "native_precipitation": self.rain,
            }
            for hour in range(72)
        ]

    async def async_forecast_daily(self) -> list[dict[str, Any]]:
        start = dt_util.start_of_local_day()
        return [
            {
                "datetime": (start + timedelta(days=day)).isoformat(),
                "native_temperature": 7,
                "native_templow": 2,
                "precipitation_probability": 40,
            }
            for day in range(5)
        ]


class Calendar(CalendarEntity):
    """One appointment and one whole day."""

    def __init__(self, name: str) -> None:
        self.entity_id = f"calendar.{name}"
        self.title = f"{SECRET_TITLE} {name}"
        self.fault: Exception | None = None
        self.hangs = False
        self.is_there = True
        self.events: list[CalendarEvent] | None = None

    @property
    def available(self) -> bool:
        return self.is_there

    @property
    def event(self) -> CalendarEvent | None:
        return None

    async def async_get_events(
        self, hass: HomeAssistant, start_date: datetime, end_date: datetime
    ) -> list[CalendarEvent]:
        if self.hangs:
            await asyncio.Event().wait()
        if self.fault:
            raise self.fault
        self.asked = (start_date, end_date)
        if self.events is not None:
            return self.events
        day = start_date.date()
        ten = start_date.replace(hour=10)
        return [
            CalendarEvent(start=ten, end=ten + timedelta(hours=1), summary=self.title),
            CalendarEvent(start=day, end=day + timedelta(days=1), summary="x" * 300),
        ]


class Home:
    """What a test does with Home Assistant, over HTTP like the frontend and the phones."""

    def __init__(
        self, hass: HomeAssistant, app: App, port: int, session: aiohttp.ClientSession
    ) -> None:
        self.hass, self.app, self.session = hass, app, session
        self.url = f"http://127.0.0.1:{port}"
        self.headers: dict[str, str] = {}
        self.webhooks: dict[str, str] = {}
        self.phones: dict[str, str] = {}
        self.now = datetime.fromisoformat(START).replace(
            tzinfo=dt_util.get_default_time_zone()
        )
        self.weather = Weather("zuhause")
        self.calendars = {name: Calendar(name) for name in ("anna", "ben", "arbeit")}
        # What the reader of the laundry basket answers; None: it does not.
        self.stand: dict[str, Any] | None = None
        self.asked = 0

    async def sign_in(self, name: str) -> dict[str, str]:
        user = await self.hass.auth.async_create_user(name, group_ids=["system-admin"])
        token = await self.hass.auth.async_create_refresh_token(
            user, "http://localhost"
        )
        return {
            "Authorization": f"Bearer {self.hass.auth.async_create_access_token(token)}"
        }

    async def add_phone(self, person: str) -> None:
        """Register as the companion app for iOS does."""
        headers = await self.sign_in(person)
        self.headers = self.headers or headers
        name = f"iPhone {person}"
        registration = {
            "app_id": "io.robbie.HomeAssistant",
            "app_name": "Home Assistant",
            "app_version": "2026.12.0",
            "device_id": f"device-{person}",
            "device_name": name,
            "manufacturer": "Apple",
            "model": "iPhone",
            "os_name": "iOS",
            "os_version": "26.2",
            "supports_encryption": False,
            "app_data": {
                "push_token": "t",
                "push_url": f"{self.app.origin}/push/{person}",
            },
        }
        url = f"{self.url}/api/mobile_app/registrations"
        async with self.session.post(
            url, json=registration, headers=headers
        ) as response:
            assert response.status == 201
            self.webhooks[person] = (await response.json())["webhook_id"]
        await self.settle()
        devices = dr.async_get(self.hass).devices
        self.phones[person] = next(
            device.id for device in devices if device.name == name
        )

    async def request(
        self, method: str, path: str, body: dict[str, Any] | None = None
    ) -> Any:
        async with self.session.request(
            method, self.url + path, json=body, headers=self.headers
        ) as response:
            assert response.status == 200, await response.text()
            return await response.json()

    async def flow(self, step: dict[str, Any] | None, body: dict[str, Any]) -> Any:
        """Start a dialog, or send a step of it."""
        path = "/api/config/config_entries/flow"
        result = await self.request(
            "POST", f"{path}/{step['flow_id']}" if step else path, body
        )
        await self.settle()
        return result

    def devices(self, person: str, **changes: Any) -> dict[str, Any]:
        usual = {
            "weather": "weather.zuhause",
            "calendars": [f"calendar.{person}"],
            "phone": self.phones[person],
            "morning": "07:00:00",
            "washer": "sensor.waschmaschine",
        }
        return {
            key: value for key, value in (usual | changes).items() if value is not None
        }

    async def connect(self, person: str, **changes: Any) -> Any:
        """Go through the whole dialog and return the config entry."""
        code = {name: code for code, name in self.app.codes.items()}[person]
        step = await self.flow(None, {"handler": "kleiderschrank"})
        step = await self.flow(
            step, {"code": f"{self.app.origin}#{code[:4]}-{code[4:]}"}
        )
        assert step["step_id"] == "devices", step
        step = await self.flow(step, self.devices(person, **changes))
        if step.get("step_id") == "washer":
            step = await self.flow(step, {"washer_done": "finished"})
        assert step["type"] == "create_entry", step
        self.app.clear()
        return self.hass.config_entries.async_get_entry(step["result"]["entry_id"])

    async def pass_time(self, until: str) -> None:
        """Let the clock run minute by minute to a time of the day, on the next day if it is over."""
        hour, minute = map(int, until.split(":"))
        while True:
            self.now += timedelta(minutes=1)
            for handle in list(self.hass.loop._scheduled):
                track = handle._callback
                if handle.cancelled() or not isinstance(
                    track, event_helper._TrackPointUTCTime
                ):
                    continue
                if track.expected_fire_timestamp <= self.now.timestamp():
                    handle.cancel()
                    track()
            await asyncio.sleep(0)
            if (self.now.hour, self.now.minute) == (hour, minute):
                break
        await self.settle()

    async def settle(self, until: Callable[[], bool] | None = None) -> None:
        """Wait until nothing is running any more, or until something has happened."""
        await self.hass.async_block_till_done()
        end = time.monotonic() + 10
        while time.monotonic() < end:
            running = [
                task
                for task in asyncio.all_tasks()
                if task.get_name().startswith("kleiderschrank")
            ]
            if until() if until else not running:
                return
            await asyncio.sleep(0.01)
        raise AssertionError(f"Still waiting: {[task.get_name() for task in running]}")

    async def tap(self, person: str, action: str) -> None:
        """Send the event of a button from the phone of someone."""
        event = {
            "event_type": "mobile_app_notification_action",
            "event_data": {"action": action},
        }
        async with self.session.post(
            f"{self.url}/api/webhook/{self.webhooks[person]}",
            json={"type": "fire_event", "data": event},
        ) as response:
            assert response.status == 200
        await self.settle()

    async def press(self, button: str) -> None:
        await self.hass.services.async_call(
            "button", "press", {"entity_id": button}, blocking=True
        )
        await self.settle()

    async def basket(
        self, reason: str = "state", tags: dict[str, int] | None = None, **changes: Any
    ) -> None:
        """Let the reader of the laundry basket speak, as its firmware does.

        `tags`: since how many seconds they are in the basket.
        """
        self.stand = {
            "tags": [
                {"tag": tag, "age": age, "sure": True}
                for tag, age in (tags or {}).items()
            ],
            "left": [],
            "seen": [],
            "near": [],
            "complete": True,
            "learning": False,
            "trouble": "",
        } | changes
        if not self.hass.services.has_service("esphome", "waeschekorb_stand"):

            async def tell(call: ServiceCall) -> Any:
                self.asked += 1
                if self.stand is None:
                    raise HomeAssistantError("not there")
                return self.stand

            self.hass.services.async_register(
                "esphome",
                "waeschekorb_stand",
                tell,
                supports_response=SupportsResponse.ONLY,
            )
        event = {"device_id": "x", "reader": "waeschekorb", "reason": reason}
        self.hass.bus.async_fire("esphome.waeschekorb", event)
        await self.settle()

    async def set_state(self, entity_id: str, state: str) -> None:
        self.hass.states.async_set(entity_id, state)
        await self.settle()


def buttons(notification: dict[str, Any]) -> dict[str, str]:
    """Return title -> id."""
    return {
        button["title"]: button["action"]
        for button in notification["data"].get("actions", [])
    }


@pytest.fixture
async def app() -> AsyncIterator[App]:
    app = App()
    server = web.Application()
    server.router.add_post("/{path:.*}", app.handle)
    runner = web.AppRunner(server, access_log=None, shutdown_timeout=0.1)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    app.origin = f"http://127.0.0.1:{runner.addresses[0][1]}"
    yield app
    for event in app.hold.values():
        event.set()
    await runner.cleanup()


@pytest.fixture
async def bare_hass(tmp_path: Path) -> AsyncIterator[HomeAssistant]:
    """The core without any integration."""
    hass = HomeAssistant(str(tmp_path))
    loader.async_setup(hass)
    hass.config.skip_pip = True
    hass.config_entries = ConfigEntries(hass, {})
    await bootstrap.async_load_base_functionality(hass)
    await async_process_ha_core_config(hass, {"time_zone": "Europe/Berlin"})
    yield hass
    await hass.async_stop(force=True)


@pytest.fixture
def log() -> Iterator[list[str]]:
    """Everything that is logged at any level. No test may leave anything private in it."""
    lines: list[str] = []
    formatter = logging.Formatter("%(levelname)s %(name)s %(message)s")
    handler = logging.Handler()
    handler.emit = lambda record: lines.append(formatter.format(record))
    root = logging.getLogger()
    level = root.level
    root.addHandler(handler)
    root.setLevel(logging.DEBUG)
    yield lines
    root.removeHandler(handler)
    root.setLevel(level)
    everything = "\n".join(lines)
    assert "kleiderschrank" in everything
    assert not re.search("ks_(anna|ben)", everything)
    assert not re.search("K7QM-?2XRD|B4NT-?W9YH|NEUA-?[0-9]{4}", everything)
    assert SECRET_TITLE not in everything
    # Home Assistant itself names entities, this integration does not.
    own = "\n".join(line for line in lines if OWN_LOGGER in line)
    assert not re.search(r"Anna|Ben|iPhone|calendar\.(anna|ben|arbeit)", own)


@pytest.fixture
async def home(
    bare_hass: HomeAssistant,
    app: App,
    monkeypatch: pytest.MonkeyPatch,
    log: list[str],
) -> AsyncIterator[Home]:
    """Home Assistant with weather, calendars and two phones; it is 6:10 in the morning."""
    hass = bare_hass
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    config = {"http": {"server_host": "127.0.0.1", "server_port": port}}
    for domain in (
        "homeassistant",
        "http",
        "config",
        "diagnostics",
        "weather",
        "calendar",
        "mobile_app",
    ):
        assert await async_setup_component(hass, domain, config), domain
    await hass.async_start()
    async with aiohttp.ClientSession() as session:
        home = Home(hass, app, port, session)
        await hass.data[WEATHER].async_add_entities([home.weather])
        await hass.data[CALENDAR].async_add_entities(home.calendars.values())
        hass.states.async_set("sensor.waschmaschine", "running")
        await home.add_phone("anna")
        await home.add_phone("ben")

        # Only what Home Assistant uses for its timers and this integration for the day.
        monkeypatch.setattr(dt_util, "utcnow", lambda: dt_util.as_utc(home.now))
        monkeypatch.setattr(dt_util, "now", lambda zone=None: home.now)
        monkeypatch.setattr(
            event_helper, "time_tracker_utcnow", lambda: dt_util.as_utc(home.now)
        )
        monkeypatch.setattr(
            event_helper, "time_tracker_timestamp", lambda: home.now.timestamp()
        )
        monkeypatch.setattr(
            event_helper, "time", SimpleNamespace(time=lambda: home.now.timestamp())
        )
        monkeypatch.setattr(api, "RETRY_AFTER", 0)
        monkeypatch.setattr(api, "CALL_LIMIT", 2)
        monkeypatch.setattr(readings, "WEATHER_LIMIT", 0.2)
        monkeypatch.setattr(readings, "CALENDAR_LIMIT", 0.2)
        monkeypatch.setattr(wardrobe, "CONTEXT_LIMIT", 1)
        yield home


def dump(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, default=str)
