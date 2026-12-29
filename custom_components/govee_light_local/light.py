"""Govee light local."""

import logging
from typing import Any, override

from govee_local_api import GoveeDevice, GoveeLightFeatures

from homeassistant.components.light import (
    ATTR_BRIGHTNESS,
    ATTR_COLOR_TEMP_KELVIN,
    ATTR_EFFECT,
    ATTR_RGB_COLOR,
    ColorMode,
    LightEntity,
    LightEntityFeature,
    filter_supported_color_modes,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from homeassistant.util import dt as dt_util

from .const import DEVICE_TIMEOUT, DOMAIN, MANUFACTURER
from .coordinator import GoveeLocalApiCoordinator, GoveeLocalConfigEntry
from .scene_library import SceneLibrary, match_effect, send_scene

_LOGGER = logging.getLogger(__name__)

_NONE_SCENE = "none"


async def async_setup_entry(
    hass: HomeAssistant,
    config_entry: GoveeLocalConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Govee light setup."""

    coordinator = config_entry.runtime_data
    library = SceneLibrary(hass)

    async def build(device: GoveeDevice) -> GoveeLight:
        return GoveeLight(coordinator, device, await library.async_effects(device.sku))

    async def add(device: GoveeDevice) -> None:
        async_add_entities([await build(device)])

    def discovery_callback(device: GoveeDevice, is_new: bool) -> bool:
        if is_new:
            hass.async_create_task(add(device))
        return True

    async_add_entities([await build(device) for device in coordinator.devices])

    await coordinator.set_discovery_callback(discovery_callback)


class GoveeLight(CoordinatorEntity[GoveeLocalApiCoordinator], LightEntity):
    """Govee Light."""

    _attr_translation_key = "govee_light"
    _attr_has_entity_name = True
    _attr_name = None
    _attr_supported_color_modes: set[ColorMode] | None = None
    _fixed_color_mode: ColorMode | None = None
    _attr_effect_list: list[str] | None = None
    _attr_effect: str | None = None
    _attr_supported_features: LightEntityFeature = LightEntityFeature(0)
    _last_color_state: (
        tuple[
            ColorMode,
            int | None,
            tuple[int, int, int] | int | None,
        ]
        | None
    ) = None

    def __init__(
        self,
        coordinator: GoveeLocalApiCoordinator,
        device: GoveeDevice,
        effects: dict[str, dict[str, Any]] | None = None,
    ) -> None:
        """Govee Light constructor."""

        super().__init__(coordinator)
        self._device = device

        self._attr_unique_id = device.fingerprint

        capabilities = device.capabilities
        color_modes = {ColorMode.ONOFF}
        if capabilities:
            if GoveeLightFeatures.COLOR_RGB & capabilities.features:
                color_modes.add(ColorMode.RGB)
            if GoveeLightFeatures.COLOR_KELVIN_TEMPERATURE & capabilities.features:
                color_modes.add(ColorMode.COLOR_TEMP)
                self._attr_max_color_temp_kelvin = 9000
                self._attr_min_color_temp_kelvin = 2000
            if GoveeLightFeatures.BRIGHTNESS & capabilities.features:
                color_modes.add(ColorMode.BRIGHTNESS)

            if GoveeLightFeatures.SCENES & capabilities.features and capabilities.scenes:
                self._attr_supported_features = LightEntityFeature.EFFECT
                self._attr_effect_list = [_NONE_SCENE, *capabilities.scenes.keys()]

        self._local_effects = effects or {}
        if self._local_effects:
            self._attr_supported_features = LightEntityFeature.EFFECT
            self._attr_effect_list = [_NONE_SCENE, *self._local_effects]

        supported_color_modes = filter_supported_color_modes(color_modes)
        self._attr_supported_color_modes = supported_color_modes
        if len(supported_color_modes) == 1:
            # If the light supports only a single color mode, set it now
            self._fixed_color_mode = next(iter(supported_color_modes))

        self._attr_device_info = DeviceInfo(
            identifiers={
                # Serial numbers are unique identifiers within a specific domain
                (DOMAIN, device.fingerprint)
            },
            name=device.sku,
            manufacturer=MANUFACTURER,
            model_id=device.sku,
            serial_number=device.fingerprint,
        )

    @property
    @override
    def available(self) -> bool:
        """Return if the device is reachable.

        The underlying library updates ``lastseen`` whenever the device
        replies to a status request. The coordinator polls every
        ``SCAN_INTERVAL``, so if we have not heard back within
        ``DEVICE_TIMEOUT`` we consider the device offline.
        """
        if not super().available:
            return False
        return dt_util.utcnow() - self._device.lastseen < DEVICE_TIMEOUT

    @property
    @override
    def is_on(self) -> bool:
        """Return true if device is on (brightness above 0)."""
        return self._device.on

    @is_on.setter
    def is_on(self, value: bool | None) -> None:
        raise AttributeError("is_on is read-only")

    @property
    @override
    def brightness(self) -> int:
        """Return the brightness of this light between 0..255."""
        return int((self._device.brightness / 100.0) * 255.0)

    @brightness.setter
    def brightness(self, value: int | None) -> None:
        raise AttributeError("brightness is read-only")

    @property
    @override
    def color_temp_kelvin(self) -> int | None:
        """Return the color temperature in Kelvin."""
        return self._device.temperature_color

    @property
    @override
    def rgb_color(self) -> tuple[int, int, int] | None:
        """Return the rgb color."""
        return self._device.rgb_color

    @rgb_color.setter
    def rgb_color(self, value: tuple[int, int, int] | None) -> None:
        raise AttributeError("rgb_color is read-only")

    @property
    @override
    def color_mode(self) -> ColorMode:
        """Return the color mode."""
        if self._fixed_color_mode:
            # The light supports only a single color mode, return it
            return self._fixed_color_mode

        # The light supports both color temperature and RGB, determine which
        # mode the light is in
        if self._device.temperature_color is not None and self._device.temperature_color > 0:
            return ColorMode.COLOR_TEMP
        return ColorMode.RGB

    @color_mode.setter
    def color_mode(self, value: ColorMode | None) -> None:
        raise AttributeError("color_mode is read-only")

    @override
    async def async_turn_on(self, **kwargs: Any) -> None:
        """Turn the device on."""
        if ATTR_BRIGHTNESS in kwargs:
            brightness: int = int((float(kwargs[ATTR_BRIGHTNESS]) / 255.0) * 100.0)
            await self.coordinator.set_brightness(self._device, brightness)

        requested = kwargs.get(ATTR_EFFECT)
        effect = match_effect(requested, self._attr_effect_list)
        if requested and effect is None:
            _LOGGER.warning("Unknown effect %r for %s", requested, self.entity_id)
        if effect and effect != _NONE_SCENE:
            self._attr_effect = effect
            self._save_last_color_state()
            if effect in self._local_effects:
                scene = self._local_effects[effect]
                transport = self._device.transport
                if transport is not None and not transport.is_closing():
                    send_scene(self._device.ip, scene, transport)
                else:
                    await self.hass.async_add_executor_job(send_scene, self._device.ip, scene)
            else:
                _LOGGER.debug("Sending built-in scene %s to %s", effect, self._device.ip)
                await self.coordinator.set_scene(self._device, effect)
        elif ATTR_RGB_COLOR in kwargs:
            self._attr_color_mode = ColorMode.RGB
            self._attr_effect = None
            self._last_color_state = None
            red, green, blue = kwargs[ATTR_RGB_COLOR]
            await self.coordinator.set_rgb_color(self._device, red, green, blue)
        elif ATTR_COLOR_TEMP_KELVIN in kwargs:
            self._attr_color_mode = ColorMode.COLOR_TEMP
            self._attr_effect = None
            self._last_color_state = None
            temperature: float = kwargs[ATTR_COLOR_TEMP_KELVIN]
            await self.coordinator.set_temperature(self._device, int(temperature))
        elif effect == _NONE_SCENE:
            self._attr_effect = None
            await self._restore_last_color_state()

        if ATTR_BRIGHTNESS in kwargs:
            brightness: int = int((float(kwargs[ATTR_BRIGHTNESS]) / 255.0) * 100.0)
            await self.coordinator.set_brightness(self._device, brightness)

        if not self.is_on or not kwargs:
            await self.coordinator.turn_on(self._device)

        self.async_write_ha_state()

    @override
    async def async_turn_off(self, **kwargs: Any) -> None:
        """Turn the device off."""
        await self.coordinator.turn_off(self._device)
        self.async_write_ha_state()

    @override
    async def async_added_to_hass(self) -> None:
        """Register update callback when entity is added."""
        await super().async_added_to_hass()
        self._device.set_update_callback(self._update_callback)

    @override
    async def async_will_remove_from_hass(self) -> None:
        """Unregister update callback when entity is removed."""
        self._device.set_update_callback(None)
        await super().async_will_remove_from_hass()

    @callback
    def _update_callback(self, device: GoveeDevice) -> None:
        """Handle device state updates pushed by the library."""
        self.async_write_ha_state()

    def _save_last_color_state(self) -> None:
        color_mode = self.color_mode
        color: tuple[int, int, int] | int | None = (
            self.color_temp_kelvin if color_mode == ColorMode.COLOR_TEMP else self.rgb_color
        )
        self._last_color_state = (color_mode, self.brightness, color)

    async def _restore_last_color_state(self) -> None:
        if self._last_color_state:
            color_mode, brightness, color = self._last_color_state
            if color_mode == ColorMode.RGB and isinstance(color, tuple):
                await self.coordinator.set_rgb_color(self._device, *color)
            elif color_mode == ColorMode.COLOR_TEMP and isinstance(color, int):
                await self.coordinator.set_temperature(self._device, color)
            if brightness:
                await self.coordinator.set_brightness(
                    self._device, int((float(brightness) / 255.0) * 100.0)
                )
            self._last_color_state = None
