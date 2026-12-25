"""Update platform (charger firmware)."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from homeassistant.components.update import UpdateEntity, UpdateEntityFeature
from homeassistant.core import callback
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers.dispatcher import async_dispatcher_connect

from .const import DOMAIN, signal_property
from .descriptions import (
    UPDATE_DESCRIPTIONS,
    WattpilotUpdateEntityDescription,
    filter_supported,
)
from .entity import WattpilotEntity
from .firmware import parse_firmware

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant
    from homeassistant.helpers.entity_platform import AddEntitiesCallback

    from .hub import WattpilotConfigEntry

PARALLEL_UPDATES = 1


async def async_setup_entry(
    _hass: HomeAssistant,
    entry: WattpilotConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up the firmware update entity."""
    hub = entry.runtime_data
    descriptions = filter_supported(
        UPDATE_DESCRIPTIONS,
        firmware=hub.firmware,
        variant=hub.variant,
        properties=hub.properties,
    )
    async_add_entities(
        WattpilotUpdate(hub, entry.entry_id, description)
        for description in descriptions
    )


def _newest_version(raw_versions: list[str]) -> str | None:
    """
    Return the raw string for the newest entry in raw_versions.

    The client's `available_firmware_versions` is an unsorted passthrough of
    the wire's "onv" property (see descriptions.py), so entries are ranked
    here by parsed Version and the original string is returned -- never a
    re-serialized one, since the charger expects its own spelling back on
    install. Entries that fail to parse are skipped for ranking; if none
    parse, the first raw entry is returned so an update still surfaces
    instead of silently vanishing.
    """
    ranked = [
        (version, raw)
        for raw in raw_versions
        if (version := parse_firmware(raw)) is not None
    ]
    if ranked:
        return max(ranked, key=lambda entry: entry[0])[1]
    return raw_versions[0] if raw_versions else None


def _is_version(value: Any) -> bool:  # noqa: ANN401 -- charger payload
    """Return whether a value can be offered: it would go back to the charger."""
    # Home Assistant compares versions through a cache, and anything
    # unhashable raised there.
    return isinstance(value, str) and bool(value.strip())


class WattpilotUpdate(WattpilotEntity, UpdateEntity):
    """Firmware update driven by onv (available) and fwv (installed)."""

    entity_description: WattpilotUpdateEntityDescription
    _offered: tuple[str, ...] = ()  # until the charger sends onv
    _attr_supported_features = (
        UpdateEntityFeature.INSTALL | UpdateEntityFeature.SPECIFIC_VERSION
    )

    async def async_added_to_hass(self) -> None:
        """
        Also track installed_version, which moves independently of onv.

        The base entity subscribes to charger_key (onv, the available
        versions). installed_version comes from a different property (fwv)
        that changes on its own once an install completes -- with no onv push
        to carry it. Without this second subscription installed_version would
        stay frozen at whatever it was when onv last changed.
        """
        await super().async_added_to_hass()
        self.async_on_remove(
            async_dispatcher_connect(
                self.hass,
                signal_property(self._entry_id, self.entity_description.installed_key),
                self._handle_installed_push,
            )
        )

    @callback
    def _handle_installed_push(self, _value: Any) -> None:  # noqa: ANN401 -- dynamically shaped charger payload
        self._attr_installed_version = self._hub.firmware
        self.async_write_ha_state()

    def _apply_value(self, value: Any) -> None:  # noqa: ANN401 -- dynamically shaped charger payload
        self._attr_installed_version = self._hub.firmware
        entries = value if isinstance(value, list) else [value]
        raw_versions = [entry for entry in entries if _is_version(entry)]
        self._offered = tuple(raw_versions)
        self._attr_latest_version = (
            _newest_version(raw_versions) or self._attr_installed_version
        )

    def version_is_newer(self, latest_version: str, installed_version: str) -> bool:
        """Compare as versions: Home Assistant cannot read a build hash."""
        latest = parse_firmware(latest_version)
        installed = parse_firmware(installed_version)
        if latest is None or installed is None:
            return latest_version != installed_version
        return latest > installed

    def _is_newer_than_installed(self, version: str | None) -> bool:
        """Return whether installing a version would be an update."""
        if version is None or self.installed_version is None:
            return True  # nothing to compare with
        return self.version_is_newer(version, self.installed_version)

    async def async_install(
        self,
        version: str | None,
        backup: bool,  # noqa: ARG002, FBT001 -- HA's UpdateEntity base signature; called by keyword
        **_kwargs: Any,  # noqa: ANN401 -- HA's UpdateEntity base signature requires **kwargs: Any
    ) -> None:
        """Install an offered version, defaulting to the displayed latest."""
        take_latest = version is None
        if version is None:
            version = self.latest_version
        # The latest falls back to the installed version when nothing is
        # offered, and the charger takes whatever it is sent.
        if version not in self._offered:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="firmware_not_offered",
                translation_placeholders={"version": str(version)},
            )
        # Home Assistant refuses only a name equal to the installed one.
        if take_latest and not self._is_newer_than_installed(version):
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="firmware_not_newer",
                translation_placeholders={"version": str(self.installed_version)},
            )
        await self._hub.async_install_firmware(version)
