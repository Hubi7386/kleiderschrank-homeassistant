"""Reads the weather and the appointments and brings them into the format of the app."""

import asyncio
from datetime import datetime, timedelta
from math import isfinite
from typing import Any

from homeassistant.components.weather import WeatherEntityFeature
from homeassistant.const import (
    ATTR_ENTITY_ID,
    ATTR_SUPPORTED_FEATURES,
    STATE_UNAVAILABLE,
    STATE_UNKNOWN,
    UnitOfTemperature,
)
from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util

from .const import LOGGER

WEATHER_LIMIT = 20
CALENDAR_LIMIT = 60
CALENDAR_DAYS = 7
# The app takes no more than this.
MAX_EVENTS = 200
MAX_TITLE = 200

_UNITS = {UnitOfTemperature.CELSIUS: "C", UnitOfTemperature.FAHRENHEIT: "F"}
_KINDS = {
    "hourly": WeatherEntityFeature.FORECAST_HOURLY,
    "daily": WeatherEntityFeature.FORECAST_DAILY,
}


# Conditions of a forecast for which the app may think of sunglasses.
SUNNY = ("sunny", "partlycloudy")


def forecast_kinds(hass: HomeAssistant, entity_id: str) -> list[str]:
    """Return which of the two usable forecasts there are; none while the entity is unavailable.

    `unknown` only means that there is no current condition; the forecast is good.
    """
    state = hass.states.get(entity_id)
    if state is None or state.state == STATE_UNAVAILABLE:
        return []
    features = state.attributes.get(ATTR_SUPPORTED_FEATURES) or 0
    return [kind for kind, feature in _KINDS.items() if features & feature]


def disturbed(hass: HomeAssistant, calendars: list[str]) -> list[str]:
    """Return the calendars that are missing or do not work."""
    return [
        entity_id
        for entity_id in calendars
        if (state := hass.states.get(entity_id)) is None
        or state.state in (STATE_UNAVAILABLE, STATE_UNKNOWN)
    ]


async def read_weather(hass: HomeAssistant, entity_id: str) -> dict[str, Any] | None:
    """Return the forecast for today and tomorrow, or None if it is not readable in time."""
    kinds = forecast_kinds(hass, entity_id)
    state = hass.states.get(entity_id)
    if not kinds or state is None:
        return None
    unit = _UNITS.get(state.attributes.get("temperature_unit", ""))
    mm = 25.4 if state.attributes.get("precipitation_unit") == "in" else 1
    answers = await asyncio.gather(
        *(
            _ask(
                hass,
                "weather",
                "get_forecasts",
                entity_id,
                {"type": kind},
                WEATHER_LIMIT,
            )
            for kind in kinds
        )
    )
    forecasts = {
        kind: (answer.get(entity_id) or {}).get("forecast") or []
        for kind, answer in zip(kinds, answers, strict=True)
    }

    today = dt_util.now().date()
    wanted = (today, today + timedelta(days=1))
    hours, days = [], []
    for item in forecasts.get("hourly", []):
        at, temp = _local(item), _number(item.get("temperature"), -150, 200)
        if at and at.date() in wanted and temp is not None:
            rain = _number(item.get("precipitation"), 0)
            hours.append(
                {
                    "at": at.isoformat(),
                    "temp": temp,
                    "rainChance": _number(
                        item.get("precipitation_probability"), 0, 100
                    ),
                    "rain": None if rain is None else round(rain * mm, 2),
                    **_sun(item.get("condition")),
                }
            )
    for item in forecasts.get("daily", []):
        at, high = _local(item), _number(item.get("temperature"), -150, 200)
        low = _number(item.get("templow"), -150, 200)
        if at and at.date() in wanted and high is not None and low is not None:
            days.append(
                {
                    "day": at.date().isoformat(),
                    "min": low,
                    "max": high,
                    "rainChance": _number(
                        item.get("precipitation_probability"), 0, 100
                    ),
                }
            )
    return (
        {"unit": unit, "hours": hours, "days": days}
        if unit and (hours or days)
        else None
    )


def _sun(condition: Any) -> dict[str, bool]:
    """Tell whether the sun shines; nothing without a condition."""
    return {"sun": condition in SUNNY} if isinstance(condition, str) else {}


async def read_events(
    hass: HomeAssistant, calendars: list[str]
) -> tuple[list[dict[str, Any]] | None, int]:
    """Return the appointments of the next seven days, and how many calendars are not readable.

    None without a calendar, and also if one of several is not readable: to the app the others
    would look like the whole week.
    """
    if not calendars:
        return None, 0
    if unusable := disturbed(hass, calendars):
        return None, len(unusable)
    start = dt_util.start_of_local_day()
    # Of the wall clock, also in the week in which the clocks change.
    end = dt_util.start_of_local_day(start.date() + timedelta(days=CALENDAR_DAYS))
    period = {"start_date_time": start.isoformat(), "end_date_time": end.isoformat()}
    answers = await asyncio.gather(
        *(
            _ask(hass, "calendar", "get_events", entity_id, period, CALENDAR_LIMIT)
            for entity_id in calendars
        )
    )
    found = [
        answer[entity_id]
        for entity_id, answer in zip(calendars, answers, strict=True)
        if entity_id in answer
    ]
    if failed := len(calendars) - len(found):
        return None, failed
    events = [
        {
            "start": event["start"],
            "end": event["end"],
            "allDay": len(event["start"]) == len("2026-01-01"),
            "title": _clean(event.get("summary") or "")[:MAX_TITLE],
        }
        for calendar in found
        for event in calendar["events"]
    ]
    return sorted(events, key=lambda event: event["start"])[:MAX_EVENTS], 0


async def _ask(
    hass: HomeAssistant,
    domain: str,
    action: str,
    entity_id: str,
    data: dict[str, Any],
    limit: int,
) -> dict[str, Any]:
    """Call an action that answers; the answer is empty if it fails or takes too long."""
    try:
        async with asyncio.timeout(limit):
            answer = await hass.services.async_call(
                domain,
                action,
                {ATTR_ENTITY_ID: entity_id, **data},
                blocking=True,
                return_response=True,
            )
            return dict(answer or {})
    except Exception as error:  # noqa: BLE001 - whatever another integration raises
        # Only its kind: the text could quote an appointment.
        LOGGER.warning(
            "%s.%s ist fehlgeschlagen: %s", domain, action, type(error).__name__
        )
        return {}


def _local(item: dict[str, Any]) -> datetime | None:
    try:
        at = dt_util.parse_datetime(str(item.get("datetime")))
        return dt_util.as_local(at) if at else None
    except (ValueError, OverflowError):
        # A day like February 30
        return None


def _clean(text: str) -> str:
    """Replace halves of characters, which cannot be sent."""
    return text.encode("utf-8", "replace").decode()


def _number(value: Any, low: float, high: float = float("inf")) -> float | None:
    """Return a value the app accepts. One bad value would make it refuse the whole message."""
    is_number = (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and isfinite(value)
    )
    return value if is_number and low <= value <= high else None
