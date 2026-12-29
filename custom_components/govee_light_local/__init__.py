"""The Govee Light local integration."""

import asyncio
from contextlib import suppress
from errno import EADDRINUSE
from ipaddress import IPv4Address
import logging

from govee_local_api.controller import LISTENING_PORT

from homeassistant.components import network
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryNotReady

from . import services, websocket
from .const import CONF_SHOW_PANEL, DATA_LIGHTS, DATA_STORE, DISCOVERY_TIMEOUT, DOMAIN
from .coordinator import GoveeLocalApiCoordinator, GoveeLocalConfigEntry
from .patterns import PatternStore
from .ui import async_setup_frontend, async_update_panel

PLATFORMS: list[Platform] = [Platform.LIGHT]

_LOGGER = logging.getLogger(__name__)


async def async_setup_entry(hass: HomeAssistant, entry: GoveeLocalConfigEntry) -> bool:
    """Set up Govee light local from a config entry."""

    if DOMAIN not in hass.data:
        store = PatternStore(hass)
        await store.async_load()
        hass.data[DOMAIN] = {DATA_STORE: store, DATA_LIGHTS: {}}
        services.async_register(hass)
        websocket.async_register(hass)
    await async_setup_frontend(hass)
    await async_update_panel(hass, entry.options.get(CONF_SHOW_PANEL, True))
    entry.async_on_unload(entry.add_update_listener(_async_options_updated))

    source_ips = await async_get_source_ips(hass)
    _LOGGER.debug("Enabled source IPs: %s", source_ips)

    coordinator: GoveeLocalApiCoordinator = GoveeLocalApiCoordinator(
        hass=hass, config_entry=entry, source_ips=source_ips
    )

    async def await_cleanup():
        cleanup_complete_events: list[asyncio.Event] = coordinator.cleanup()
        with suppress(TimeoutError):
            await asyncio.gather(
                *[
                    asyncio.wait_for(cleanup_complete_event.wait(), 1)
                    for cleanup_complete_event in cleanup_complete_events
                ]
            )

    entry.async_on_unload(await_cleanup)

    try:
        await coordinator.start()
    except OSError as ex:
        if ex.errno != EADDRINUSE:
            _LOGGER.error("Start failed, errno: %d", ex.errno)
            return False
        _LOGGER.error("Port %s already in use", LISTENING_PORT)
        raise ConfigEntryNotReady(
            translation_domain=DOMAIN,
            translation_key="port_in_use",
            translation_placeholders={"port": str(LISTENING_PORT)},
        ) from ex

    await coordinator.async_config_entry_first_refresh()

    try:
        async with asyncio.timeout(delay=DISCOVERY_TIMEOUT):
            while not coordinator.devices:
                await asyncio.sleep(delay=1)
    except TimeoutError as ex:
        raise ConfigEntryNotReady(
            translation_domain=DOMAIN, translation_key="no_devices_found"
        ) from ex

    entry.runtime_data = coordinator
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def _async_options_updated(hass: HomeAssistant, entry: GoveeLocalConfigEntry) -> None:
    await async_update_panel(hass, entry.options.get(CONF_SHOW_PANEL, True))


async def async_unload_entry(hass: HomeAssistant, entry: GoveeLocalConfigEntry) -> bool:
    """Unload a config entry."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def async_get_source_ips(
    hass: HomeAssistant,
) -> set[str]:
    """Get the source ips for Govee local."""
    source_ips = await network.async_get_enabled_source_ips(hass)
    return {str(source_ip) for source_ip in source_ips if isinstance(source_ip, IPv4Address)}
