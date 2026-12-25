"""
Home Assistant's test helpers, from whichever test plugin is installed.

Home Assistant ships its own, pytest-homeassistant, from 2026.11 on. The one
it replaced ended with 2026.10 and stays for the declared minimum; drop the
fallback once hacs.json reaches 2026.11.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

try:
    from pytest_homeassistant.common import (
        MockConfigEntry,
        MockEntityPlatform,
        async_fire_time_changed,
        mock_restore_cache_with_extra_data,
    )
except ImportError:
    from pytest_homeassistant_custom_component.common import (
        MockConfigEntry,
        MockEntityPlatform,
        async_fire_time_changed,
        mock_restore_cache_with_extra_data,
    )

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant
    from homeassistant.helpers.entity import Entity

__all__ = [
    "MockConfigEntry",
    "MockEntityPlatform",
    "add_to_platform",
    "async_fire_time_changed",
    "mock_restore_cache_with_extra_data",
]


async def add_to_platform(hass: HomeAssistant, entity: Entity, entity_id: str) -> None:
    """
    Add one entity the way Home Assistant does, under an entity ID of choice.

    Setting its hass by hand leaves it without a platform, which Home
    Assistant reports and is going to refuse.
    """
    platform = MockEntityPlatform(
        hass, domain=entity_id.partition(".")[0], platform_name="wattpilot"
    )
    entity.add_to_platform_start(hass, platform, None)
    entity.entity_id = entity_id
    await entity.add_to_platform_finish()
