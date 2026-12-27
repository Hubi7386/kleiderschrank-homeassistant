"""The download for a report of an error.

Built from single values instead of leaving something out: no token, no address, no titles of
appointments and no names of entities, which often are names of people.
"""

from typing import Any

from homeassistant.core import HomeAssistant

from . import phone, readings
from .wardrobe import WardrobeEntry


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: WardrobeEntry
) -> dict[str, Any]:
    """Return the state of one person's connection."""
    wardrobe = entry.runtime_data
    report = wardrobe.last_report
    washer = hass.states.get(wardrobe.washer) if wardrobe.washer else None
    return {
        "forecasts": readings.forecast_kinds(hass, wardrobe.weather),
        "calendars": len(wardrobe.calendars),
        "calendars_disturbed": len(readings.disturbed(hass, wardrobe.calendars)),
        "phone_found": phone.notify_action(hass, wardrobe.phone) is not None,
        "morning": wardrobe.morning.isoformat("minutes") if wardrobe.morning else None,
        "washer_chosen": wardrobe.washer is not None,
        "washer_found": washer is not None,
        "last_report": report._asdict() if report else None,
        "last_status": wardrobe.last_status,
    }
