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
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from homeassistant.util import dt as dt_util

from .const import DATA_LIGHTS, DATA_STORE, DEVICE_TIMEOUT, DOMAIN, MANUFACTURER
from .coordinator import GoveeLocalApiCoordinator, GoveeLocalConfigEntry
from .patterns import MODE_LEDS, PatternStore, pattern_label, pattern_name
from .preview import animation
from .scene_library import SceneLibrary, match_effect, send_scene, send_segments
from .segments import (
    MAX_SEGMENTS,
    default_count,
    dims_dark_segments,
    led_scene,
    light_all_packets,
    max_count,
    resample,
    rgbic_code,
    segment_packets,
)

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
    store: PatternStore = hass.data[DOMAIN][DATA_STORE]

    async def build(device: GoveeDevice) -> GoveeLight:
        return GoveeLight(coordinator, device, await library.async_effects(device.sku), store)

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
    _maybe_dimmed = True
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
        store: PatternStore | None = None,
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
        self._store = store
        self._pattern_effects: dict[str, str] = {}
        self._base_effects = list(self._attr_effect_list or [])
        if self._local_effects:
            self._attr_supported_features = LightEntityFeature.EFFECT
            self._attr_effect_list = [_NONE_SCENE, *self._local_effects]
            self._base_effects = list(self._attr_effect_list)
        self._previews: list[dict[str, Any]] | None = None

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

    @property
    @override
    def brightness(self) -> int:
        """Return the brightness of this light between 0..255."""
        return int((self._device.brightness / 100.0) * 255.0)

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

    @override
    async def async_turn_on(self, **kwargs: Any) -> None:
        """Turn the device on."""

        requested = kwargs.get(ATTR_EFFECT)
        pattern = pattern_name(requested, self._store.patterns if self._store else ())
        if pattern is not None:
            label = f"{pattern_label(self.hass.config.language)} · {pattern}"
            if label not in self._pattern_effects:
                self._refresh_patterns()
            requested = label
            kwargs[ATTR_EFFECT] = label
        effect = match_effect(requested, self._attr_effect_list)
        if requested and effect is None:
            _LOGGER.warning("Unknown effect %r for %s", requested, self.entity_id)
        if effect and effect != _NONE_SCENE:
            self._attr_effect = effect
            self._save_last_color_state()
            if effect in self._pattern_effects:
                if not self.is_on:
                    await self.coordinator.turn_on(self._device)
                await self._async_send_pattern(effect)
            elif effect in self._local_effects:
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
            await self._async_light_all_segments()
        elif ATTR_COLOR_TEMP_KELVIN in kwargs:
            self._attr_color_mode = ColorMode.COLOR_TEMP
            self._attr_effect = None
            self._last_color_state = None
            temperature: float = kwargs[ATTR_COLOR_TEMP_KELVIN]
            await self.coordinator.set_temperature(self._device, int(temperature))
            await self._async_light_all_segments()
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
        self.hass.data[DOMAIN][DATA_LIGHTS][self.entity_id] = self
        if self._store:
            self._refresh_patterns()
            self.async_on_remove(self._store.add_listener(self._patterns_changed))

    @override
    async def async_will_remove_from_hass(self) -> None:
        """Unregister update callback when entity is removed."""
        self._device.set_update_callback(None)
        self.hass.data[DOMAIN][DATA_LIGHTS].pop(self.entity_id, None)
        await super().async_will_remove_from_hass()

    @property
    def fingerprint(self) -> str:
        return str(self._device.fingerprint)

    @property
    def sku(self) -> str:
        return str(self._device.sku)

    @property
    def reported_segments(self) -> int:
        capabilities = self._device.capabilities
        return int(capabilities.segments_count or 0) if capabilities else 0

    @property
    def max_segment_count(self) -> int:
        return max_count(self.sku, self.reported_segments)

    @property
    def rgbic_code(self) -> int | None:
        return rgbic_code(self._local_effects.values())

    @property
    def supports_led_patterns(self) -> bool:
        return self.rgbic_code is not None

    @property
    def segment_count(self) -> int:
        if not self._store:
            return default_count(self.sku, self.reported_segments)
        count = self._store.segment_count(
            self._device.fingerprint, self.sku, self.reported_segments
        )
        return min(count, self.max_segment_count)

    @property
    def scene_previews(self) -> list[dict[str, Any]]:
        if self._previews is None:
            previews = []
            for effect, scene in self._local_effects.items():
                category, _, name = effect.rpartition(" · ")
                previews.append(
                    {
                        "effect": effect,
                        "category": category,
                        "name": name or effect,
                        "anim": animation(scene),
                    }
                )
            self._previews = previews
        return self._previews

    def _refresh_patterns(self) -> None:
        label = pattern_label(self.hass.config.language)
        patterns = self._store.patterns if self._store else {}
        self._pattern_effects = {f"{label} · {name}": name for name in patterns}
        effects = list(self._base_effects)
        if self._pattern_effects:
            effects = [*(effects or [_NONE_SCENE]), *self._pattern_effects]
        self._attr_effect_list = effects or None
        if effects:
            self._attr_supported_features |= LightEntityFeature.EFFECT
        if self._attr_effect and self._attr_effect not in effects:
            self._attr_effect = None

    @callback
    def _patterns_changed(self) -> None:
        self._refresh_patterns()
        self.async_write_ha_state()

    def _pattern_colors(self, effect: str) -> list[str | None]:
        name = self._pattern_effects[effect]
        colors = self._store.patterns.get(name, []) if self._store else []
        return resample(colors, self.segment_count)

    async def _async_send_pattern(self, effect: str) -> None:
        name = self._pattern_effects.get(effect)
        if not name:
            return
        code = self.rgbic_code
        if (
            self._store
            and self._store.pattern_mode(name) == MODE_LEDS
            and code is not None
            and (colors := self._store.patterns.get(name))
        ):
            await self.hass.async_add_executor_job(
                send_scene,
                self._device.ip,
                led_scene(code, colors[:MAX_SEGMENTS], name=name, sku=self.sku),
            )
            return
        await self._async_send_segments(self._segment_packets(self._pattern_colors(effect)))

    def _segment_packets(self, colors: list[str | None]) -> list[bytes]:
        return segment_packets(colors, dims_dark_segments(self.sku))

    async def _async_send_segments(self, packets: list[bytes]) -> None:
        self._maybe_dimmed = True
        await self.hass.async_add_executor_job(send_segments, self._device.ip, packets)

    async def _async_light_all_segments(self) -> None:
        if not self._maybe_dimmed or not dims_dark_segments(self.sku):
            return
        self._maybe_dimmed = False
        await self.hass.async_add_executor_job(
            send_segments, self._device.ip, light_all_packets(self.max_segment_count)
        )

    async def async_paint(self, colors: list[str | None], final: bool = True) -> None:
        if not self.available:
            raise HomeAssistantError(f"{self.entity_id} is not responding")
        packets = self._segment_packets(colors[: self.segment_count])
        if not self.is_on:
            await self.coordinator.turn_on(self._device)
        await self._async_send_segments(packets)
        if final:
            self._attr_effect = None
            self._last_color_state = None
            self.async_write_ha_state()

    async def async_paint_leds(self, colors: list[str | None], final: bool = True) -> None:
        if not self.available:
            raise HomeAssistantError(f"{self.entity_id} is not responding")
        code = self.rgbic_code
        if code is None:
            raise HomeAssistantError(f"{self.entity_id} does not support per-LED patterns")
        scene = led_scene(code, colors, sku=self.sku)
        if not self.is_on:
            await self.coordinator.turn_on(self._device)
        await self.hass.async_add_executor_job(send_scene, self._device.ip, scene)
        if final:
            self._attr_effect = None
            self._last_color_state = None
            self.async_write_ha_state()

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
            if color:
                await self._async_light_all_segments()
            if brightness:
                await self.coordinator.set_brightness(
                    self._device, int((float(brightness) / 255.0) * 100.0)
                )
            self._last_color_state = None
