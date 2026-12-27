"""Connects Home Assistant to the wardrobe app Kleiderschrank, one config entry per person."""

from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers import issue_registry as ir

from .const import CONF_PHONE, CONF_WEATHER, DOMAIN
from .wardrobe import Wardrobe, WardrobeEntry, issue_id

PLATFORMS = [Platform.BUTTON]


async def async_setup_entry(hass: HomeAssistant, entry: WardrobeEntry) -> bool:
    """Start for one person. The app is not called yet, so it may be offline."""
    entry.runtime_data = Wardrobe(hass, entry)
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    entry.runtime_data.start()
    return True


async def async_unload_entry(hass: HomeAssistant, entry: WardrobeEntry) -> bool:
    """Stop; Home Assistant removes the listeners and cancels what is still running."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def async_remove_entry(hass: HomeAssistant, entry: WardrobeEntry) -> None:
    """Take back what was reported about the devices."""
    for key in (CONF_PHONE, CONF_WEATHER):
        ir.async_delete_issue(hass, DOMAIN, issue_id(key, entry))
