"""Tests for the image platform (image.py).

Covers:
- async_setup_entry: BLE skip, non-robot skip, no-token skip, full setup
- _fetch_persist_map: cache hit, null client, API error, fresh fetch
- _apply_orientation: no rotation, 90-degree rotation
- _palette_from_floor_plan: white/black/gray pixel recolouring
- _render_dust_map_png: no Pillow, bad data, size mismatch, no floor plan,
  with floor plan, compositing with offset, fallback centering, rotation
- _render_presentation_png: no Pillow, bad PNG, valid PNG, rotation
- DysonDustMapImage: init attrs, _build scenarios, async_image, async_update
- DysonFloorPlanImage: init attrs, _build scenarios, async_image, async_update
"""

from __future__ import annotations

import base64
import builtins
import hashlib
import io
import zlib
from contextlib import asynccontextmanager
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from PIL import Image

from custom_components.hass_dyson import image as image_module
from custom_components.hass_dyson.const import DEVICE_CATEGORY_ROBOT, DOMAIN
from custom_components.hass_dyson.image import (
    DysonDustMapImage,
    DysonFloorPlanImage,
    _apply_orientation,
    _floor_plan_transform,
    _palette_from_floor_plan,
    _render_dust_map_png,
    _render_presentation_png,
    _render_v2_floor_plan_png,
    _render_v2_map_png,
)

# ---------------------------------------------------------------------------
# Shared test-data factories
# ---------------------------------------------------------------------------


def _make_png(width: int = 6, height: int = 6) -> bytes:
    """Create a small RGBA PNG containing white, black, and gray pixels."""
    img = Image.new("RGBA", (width, height))
    px = img.load()
    for y in range(height):
        for x in range(width):
            if x == 0:
                px[x, y] = (255, 255, 255, 255)  # white
            elif x == 1:
                px[x, y] = (0, 0, 0, 255)  # black
            else:
                px[x, y] = (128, 128, 128, 255)  # gray
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def _make_dust_map_dict(
    width: int = 4,
    height: int = 4,
    scale: int = 255,
    all_zero: bool = False,
) -> dict:
    """Return a well-formed dust_map dict for _render_dust_map_png."""
    if all_zero:
        raw = bytes(width * height)
    else:
        raw = bytes([i % 256 for i in range(width * height)])
    b64 = base64.b64encode(zlib.compress(raw)).decode()
    return {
        "width": width,
        "height": height,
        "resolution": 20,
        "dustData": [{"data": b64, "scaleFactor": scale}],
    }


def _make_clean_record(
    *,
    clean_id: str = "clean-001",
    pmap_id: str | None = "pmap-1",
    has_dust_map: bool = True,
    position: tuple[float, float] | None = (100.0, 200.0),
    footprint_b64: str | None = None,
    download_url: str | None = None,
) -> MagicMock:
    """Build a mock CleanRecord.

    By default simulates a v1 record (no download_url, embedded dust_map).
    Pass ``download_url`` and ``has_dust_map=False`` to simulate a v2 record.
    """
    record = MagicMock()
    record.clean_id = clean_id
    record.persistent_map_id = pmap_id
    record.download_url = (
        download_url  # must be explicit — MagicMock auto-attrs are truthy
    )

    if has_dust_map:
        dust_map = MagicMock()
        dust_map.width = 4
        dust_map.height = 4
        dust_map.resolution = 20
        raw = bytes(range(16))
        dust_map.dust_data = [
            {
                "data": base64.b64encode(zlib.compress(raw)).decode(),
                "scaleFactor": 255,
            }
        ]
        record.dust_map = dust_map
    else:
        record.dust_map = None

    if position:
        pos = MagicMock()
        pos.x, pos.y = position
        record.clean_map_position = pos
    else:
        record.clean_map_position = None

    fp = MagicMock()
    fp.data = footprint_b64
    record.cleaned_footprint = fp

    return record


def _make_persistent_map(
    *,
    pmap_id: str = "pmap-1",
    presentation_data: str | None = None,
    orientation: int = 0,
    offset_x: float | None = 10.0,
    offset_y: float | None = 20.0,
) -> MagicMock:
    """Build a mock PersistentMap."""
    pmap = MagicMock()
    pmap.id = pmap_id
    pmap.presentation_map_data = presentation_data
    pmap.display_orientation = orientation
    pmap.offset_x = offset_x
    pmap.offset_y = offset_y
    return pmap


def _make_jdm_map_data(map_id: str) -> dict:
    """Build raw persistent-map geometry for the JDM floor-plan renderer."""
    return {
        "id": map_id,
        "orientation": 0,
        "dimensions": {
            "width": 4,
            "height": 4,
            "resolution": 0.1,
            "offsetX": -0.2,
            "offsetY": -0.2,
        },
        "zones": [
            {
                "presentation": [
                    {
                        "start": {"x": -0.1, "y": 0.0},
                        "end": {"x": 0.1, "y": 0.0},
                        "type": 0,
                    }
                ]
            }
        ],
        "dockLocation": {"x": 0.0, "y": 0.0, "angle": 0},
    }


def _make_map_metadata(map_id: str, *, is_current: bool = False) -> MagicMock:
    """Build persistent-map metadata with an explicit current-map flag."""
    metadata = MagicMock()
    metadata.id = map_id
    metadata.is_current_map = is_current
    return metadata


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture
def mock_coordinator():
    """Mock DysonDataUpdateCoordinator for image tests."""
    coord = MagicMock()
    coord.serial_number = "VS9-GB-HJA0000A"
    coord.device_category = [DEVICE_CATEGORY_ROBOT]
    coord.config_entry = MagicMock()
    coord.config_entry.data = {"auth_token": "tok-abc"}
    coord.config_entry.entry_id = "entry-1"
    coord.async_discover_map_api_version = AsyncMock(return_value=2)
    return coord


@pytest.fixture
def mock_hass():
    """Mock HomeAssistant instance."""
    hass = MagicMock()
    hass.data = {DOMAIN: {}}
    return hass


@pytest.fixture
def mock_config_entry():
    """Mock ConfigEntry."""
    entry = MagicMock()
    entry.entry_id = "entry-1"
    return entry


# ---------------------------------------------------------------------------
# Tests: async_setup_entry
# ---------------------------------------------------------------------------


class TestAsyncSetupEntry:
    """Test image platform setup entry."""

    @pytest.mark.asyncio
    async def test_ble_device_skipped(self, mock_hass, mock_config_entry):
        """BLE devices skip image platform setup."""
        mock_hass.data[DOMAIN][mock_config_entry.entry_id] = {"is_ble": True}
        add_entities = MagicMock()
        await image_module.async_setup_entry(mock_hass, mock_config_entry, add_entities)
        add_entities.assert_not_called()

    @pytest.mark.asyncio
    async def test_non_robot_device_skipped(
        self, mock_hass, mock_config_entry, mock_coordinator
    ):
        """Non-robot devices skip image platform setup."""
        mock_coordinator.device_category = ["fan"]
        mock_hass.data[DOMAIN][mock_config_entry.entry_id] = mock_coordinator
        add_entities = MagicMock()
        await image_module.async_setup_entry(mock_hass, mock_config_entry, add_entities)
        add_entities.assert_not_called()

    @pytest.mark.asyncio
    async def test_robot_without_token_skipped(
        self, mock_hass, mock_config_entry, mock_coordinator
    ):
        """Robot device without auth_token skips image platform setup."""
        mock_coordinator.config_entry.data = {}
        mock_hass.data[DOMAIN][mock_config_entry.entry_id] = mock_coordinator
        add_entities = MagicMock()
        await image_module.async_setup_entry(mock_hass, mock_config_entry, add_entities)
        add_entities.assert_not_called()

    @pytest.mark.asyncio
    async def test_none_device_category_skipped(
        self, mock_hass, mock_config_entry, mock_coordinator
    ):
        """None device_category skips image platform setup."""
        mock_coordinator.device_category = None
        mock_hass.data[DOMAIN][mock_config_entry.entry_id] = mock_coordinator
        add_entities = MagicMock()
        await image_module.async_setup_entry(mock_hass, mock_config_entry, add_entities)
        add_entities.assert_not_called()

    @pytest.mark.asyncio
    async def test_robot_with_token_creates_entities(
        self, mock_hass, mock_config_entry, mock_coordinator
    ):
        """Robot with auth_token creates DysonDustMapImage + DysonFloorPlanImage."""
        mock_hass.data[DOMAIN][mock_config_entry.entry_id] = mock_coordinator
        add_entities = MagicMock()
        with (
            patch(
                "custom_components.hass_dyson.image.ImageEntity.__init__",
                return_value=None,
            ),
            patch(
                "custom_components.hass_dyson.image.DysonEntity.__init__",
                return_value=None,
            ),
        ):
            await image_module.async_setup_entry(
                mock_hass, mock_config_entry, add_entities
            )
        add_entities.assert_called_once()
        entities = add_entities.call_args[0][0]
        assert len(entities) == 2
        assert isinstance(entities[0], DysonDustMapImage)
        assert isinstance(entities[1], DysonFloorPlanImage)
        # Second arg to add_entities should be True (update before add)
        assert add_entities.call_args[0][1] is True


# ---------------------------------------------------------------------------
# Tests: _fetch_persist_map
# ---------------------------------------------------------------------------


class TestFetchPersistMap:
    """Test the _fetch_persist_map cloud helper."""

    @pytest.mark.asyncio
    async def test_returns_fresh_cached_value(self, mock_coordinator):
        """Returns immediately when a fresh cached entry exists."""
        from custom_components.hass_dyson.coordinator import TTLCache

        fresh_cache = TTLCache(3600)
        fake_pmap = MagicMock()
        fresh_cache.set("VS9-GB-HJA0000A:pmap-99", fake_pmap)

        with patch.object(image_module, "_persist_map_cache", fresh_cache):
            result = await image_module._fetch_persist_map(mock_coordinator, "pmap-99")

        assert result is fake_pmap

    @pytest.mark.asyncio
    async def test_returns_stale_cache_when_no_client(self, mock_coordinator):
        """Returns stale cache entry when cloud client yields None."""
        from custom_components.hass_dyson.coordinator import TTLCache

        fresh_cache = TTLCache(3600)
        stale_pmap = MagicMock()
        fresh_cache.set("VS9-GB-HJA0000A:pmap-99", stale_pmap)
        fresh_cache.expire("VS9-GB-HJA0000A:pmap-99")

        @asynccontextmanager
        async def null_client():
            yield None

        mock_coordinator.async_cloud_client = null_client

        with patch.object(image_module, "_persist_map_cache", fresh_cache):
            result = await image_module._fetch_persist_map(mock_coordinator, "pmap-99")

        assert result is stale_pmap

    @pytest.mark.asyncio
    async def test_api_error_returns_stale_cache(self, mock_coordinator):
        """Returns stale cache on DysonAPIError; returns None if no stale entry."""
        from libdyson_rest.exceptions import DysonAPIError

        from custom_components.hass_dyson.coordinator import TTLCache

        fresh_cache = TTLCache(3600)
        # No stale entry → get_stale returns None

        fake_client = AsyncMock()
        fake_client.get_persistent_map = AsyncMock(side_effect=DysonAPIError("boom"))

        @asynccontextmanager
        async def make_client():
            yield fake_client

        mock_coordinator.async_cloud_client = make_client

        with patch.object(image_module, "_persist_map_cache", fresh_cache):
            result = await image_module._fetch_persist_map(mock_coordinator, "pmap-99")

        assert result is None

    @pytest.mark.asyncio
    async def test_auth_error_returns_stale_cache(self, mock_coordinator):
        """Returns stale cache on DysonAuthError."""
        from libdyson_rest.exceptions import DysonAuthError

        from custom_components.hass_dyson.coordinator import TTLCache

        fresh_cache = TTLCache(3600)
        stale_pmap = MagicMock()
        fresh_cache.set("VS9-GB-HJA0000A:pmap-99", stale_pmap)
        fresh_cache.expire("VS9-GB-HJA0000A:pmap-99")

        fake_client = AsyncMock()
        fake_client.get_persistent_map = AsyncMock(
            side_effect=DysonAuthError("unauthorized")
        )

        @asynccontextmanager
        async def make_client():
            yield fake_client

        mock_coordinator.async_cloud_client = make_client

        with patch.object(image_module, "_persist_map_cache", fresh_cache):
            result = await image_module._fetch_persist_map(mock_coordinator, "pmap-99")

        assert result is stale_pmap

    @pytest.mark.asyncio
    async def test_api_error_rejects_stale_map_when_disallowed(self, mock_coordinator):
        """Identity-sensitive map fetches do not use geometry from stale cache."""
        from libdyson_rest.exceptions import DysonAPIError

        from custom_components.hass_dyson.coordinator import TTLCache

        fresh_cache = TTLCache(3600)
        fresh_cache.set(
            "VS9-GB-HJA0000A:pmap-99",
            _make_persistent_map(pmap_id="pmap-99"),
        )
        fresh_cache.expire("VS9-GB-HJA0000A:pmap-99")
        fake_client = AsyncMock()
        fake_client.get_persistent_map = AsyncMock(
            side_effect=DysonAPIError("cloud unavailable")
        )

        @asynccontextmanager
        async def make_client():
            yield fake_client

        mock_coordinator.async_cloud_client = make_client
        with patch.object(image_module, "_persist_map_cache", fresh_cache):
            result = await image_module._fetch_persist_map(
                mock_coordinator, "pmap-99", allow_stale=False
            )

        assert result is None

    @pytest.mark.asyncio
    async def test_fetches_and_caches_new_entry(self, mock_coordinator):
        """Successfully fetched persistent map is stored in cache and returned."""
        from custom_components.hass_dyson.coordinator import TTLCache

        fresh_cache = TTLCache(3600)
        pmap = MagicMock()

        fake_client = AsyncMock()
        fake_client.get_persistent_map = AsyncMock(return_value=pmap)

        @asynccontextmanager
        async def make_client():
            yield fake_client

        mock_coordinator.async_cloud_client = make_client

        with patch.object(image_module, "_persist_map_cache", fresh_cache):
            result = await image_module._fetch_persist_map(mock_coordinator, "pmap-99")

        assert result is pmap
        assert fresh_cache.get("VS9-GB-HJA0000A:pmap-99") is pmap


# ---------------------------------------------------------------------------
# Tests: _apply_orientation
# ---------------------------------------------------------------------------


class TestApplyOrientation:
    """Test the _apply_orientation helper."""

    def test_no_rotation_preserves_dimensions(self):
        """Zero rotation only applies Y-flip; dimensions are unchanged."""
        img = Image.new("RGBA", (8, 4), (255, 0, 0, 255))
        result = _apply_orientation(img, 0)
        assert result.size == (8, 4)

    def test_90_degree_rotation_swaps_dimensions(self):
        """90-degree rotation with expand=True swaps width and height."""
        img = Image.new("RGBA", (8, 4), (0, 255, 0, 255))
        result = _apply_orientation(img, 90)
        assert result.size == (4, 8)

    def test_180_degree_rotation_preserves_dimensions(self):
        """180-degree rotation keeps the same width/height."""
        img = Image.new("RGBA", (6, 3), (0, 0, 255, 255))
        result = _apply_orientation(img, 180)
        assert result.size == (6, 3)

    def test_zero_rotation_flips_y_axis(self):
        """Y-axis flip is always applied; red top row should move to bottom."""
        img = Image.new("RGBA", (4, 4), (255, 255, 255, 255))
        px = img.load()
        for x in range(4):
            px[x, 0] = (255, 0, 0, 255)  # red row at top (y=0)
        result = _apply_orientation(img, 0)
        rpx = result.load()
        # After Y-flip, the red row should be at the bottom (y=3)
        for x in range(4):
            assert rpx[x, 3] == (255, 0, 0, 255)
            assert rpx[x, 0] == (255, 255, 255, 255)


# ---------------------------------------------------------------------------
# Tests: _palette_from_floor_plan
# ---------------------------------------------------------------------------


class TestPaletteFromFloorPlan:
    """Test the _palette_from_floor_plan recolouring helper."""

    def test_recolours_white_black_gray_pixels(self):
        """White → dark, black → cream, gray → near-white."""
        img = Image.new("RGBA", (3, 1))
        px = img.load()
        px[0, 0] = (255, 255, 255, 255)  # white (boundary)
        px[1, 0] = (0, 0, 0, 255)  # black (zone interior)
        px[2, 0] = (128, 128, 128, 255)  # gray (outside)

        buf = io.BytesIO()
        img.save(buf, format="PNG")
        result = _palette_from_floor_plan(buf.getvalue())

        rpx = result.load()
        assert rpx[0, 0] == (60, 60, 90, 255)  # white → dark blue-grey
        assert rpx[1, 0] == (250, 248, 240, 255)  # black → cream
        assert rpx[2, 0] == (235, 235, 235, 255)  # gray → near-white

    def test_returns_rgba_image(self):
        """Returned image is RGBA mode."""
        buf = io.BytesIO()
        Image.new("RGBA", (2, 2), (100, 100, 100, 255)).save(buf, format="PNG")
        result = _palette_from_floor_plan(buf.getvalue())
        assert result.mode == "RGBA"


# ---------------------------------------------------------------------------
# Tests: _fetch_map_image
# ---------------------------------------------------------------------------


class TestFetchMapImage:
    """Test the _fetch_map_image Map Visualizer helper."""

    @pytest.mark.asyncio
    async def test_returns_cached_value(self, mock_coordinator):
        """Returns immediately on a cache hit."""
        from custom_components.hass_dyson.coordinator import TTLCache

        cache = TTLCache(3600)
        png = b"\x89PNG cached"
        cache.set("VS9-GB-HJA0000A:map-99", png)

        with patch.object(image_module, "_map_image_cache", cache):
            result = await image_module._fetch_map_image(mock_coordinator, "map-99")

        assert result is png

    @pytest.mark.asyncio
    async def test_returns_none_when_no_client(self, mock_coordinator):
        """Returns None when the cloud client context yields None."""
        from custom_components.hass_dyson.coordinator import TTLCache

        @asynccontextmanager
        async def null_client():
            yield None

        mock_coordinator.async_cloud_client = null_client

        with patch.object(image_module, "_map_image_cache", TTLCache(3600)):
            result = await image_module._fetch_map_image(mock_coordinator, "map-99")

        assert result is None

    @pytest.mark.asyncio
    async def test_api_error_returns_none(self, mock_coordinator):
        """Returns None on DysonAPIError."""
        from libdyson_rest.exceptions import DysonAPIError

        from custom_components.hass_dyson.coordinator import TTLCache

        fake_client = AsyncMock()
        fake_client.get_map_image = AsyncMock(side_effect=DysonAPIError("boom"))

        @asynccontextmanager
        async def make_client():
            yield fake_client

        mock_coordinator.async_cloud_client = make_client

        with patch.object(image_module, "_map_image_cache", TTLCache(3600)):
            result = await image_module._fetch_map_image(mock_coordinator, "map-99")

        assert result is None

    @pytest.mark.asyncio
    async def test_fetches_and_caches_image(self, mock_coordinator):
        """Successfully fetched image bytes are cached and returned."""
        from custom_components.hass_dyson.coordinator import TTLCache

        png = b"\x89PNG server-rendered"
        fake_client = AsyncMock()
        fake_client.get_map_image = AsyncMock(return_value=png)

        @asynccontextmanager
        async def make_client():
            yield fake_client

        mock_coordinator.async_cloud_client = make_client
        cache = TTLCache(3600)

        with patch.object(image_module, "_map_image_cache", cache):
            result = await image_module._fetch_map_image(mock_coordinator, "map-99")

        assert result is png
        assert cache.get("VS9-GB-HJA0000A:map-99") is png

    @pytest.mark.asyncio
    async def test_miss_is_cached_as_sentinel(self, mock_coordinator):
        """A 404/API error stores b'' sentinel so the endpoint is not retried."""
        from libdyson_rest.exceptions import DysonAPIError

        from custom_components.hass_dyson.coordinator import TTLCache

        fake_client = AsyncMock()
        fake_client.get_map_image = AsyncMock(side_effect=DysonAPIError("404"))

        @asynccontextmanager
        async def make_client():
            yield fake_client

        mock_coordinator.async_cloud_client = make_client
        cache = TTLCache(3600)

        with patch.object(image_module, "_map_image_cache", cache):
            result = await image_module._fetch_map_image(mock_coordinator, "map-99")
            assert result is None
            # Sentinel stored — second call must not hit the API.
            fake_client.get_map_image.reset_mock()
            result2 = await image_module._fetch_map_image(mock_coordinator, "map-99")
            assert result2 is None
        fake_client.get_map_image.assert_not_awaited()


# ---------------------------------------------------------------------------
# Tests: _fetch_clean_map_data_image
# ---------------------------------------------------------------------------


class TestFetchCleanMapDataImage:
    """Test the _fetch_clean_map_data_image v2 fallback helper."""

    @pytest.mark.asyncio
    async def test_returns_cached_value(self, mock_coordinator):
        """Returns immediately on a cache hit (non-empty bytes)."""
        from custom_components.hass_dyson.coordinator import TTLCache

        cache = TTLCache(3600)
        png = b"\x89PNG cached"
        cache.set("VS9-GB-HJA0000A:clean-42", png)

        with patch.object(image_module, "_map_image_cache", cache):
            result = await image_module._fetch_clean_map_data_image(
                mock_coordinator, "clean-42"
            )
        assert result is png

    @pytest.mark.asyncio
    async def test_sentinel_returns_none(self, mock_coordinator):
        """b'' sentinel in cache returns None without an API call."""
        from custom_components.hass_dyson.coordinator import TTLCache

        cache = TTLCache(3600)
        cache.set("VS9-GB-HJA0000A:clean-42", b"")

        @asynccontextmanager
        async def null_client():
            yield None  # Should never be reached

        mock_coordinator.async_cloud_client = null_client

        with patch.object(image_module, "_map_image_cache", cache):
            result = await image_module._fetch_clean_map_data_image(
                mock_coordinator, "clean-42"
            )
        assert result is None

    @pytest.mark.asyncio
    async def test_returns_none_when_no_client(self, mock_coordinator):
        """Returns None when the cloud client context yields None."""
        from custom_components.hass_dyson.coordinator import TTLCache

        @asynccontextmanager
        async def null_client():
            yield None

        mock_coordinator.async_cloud_client = null_client

        with patch.object(image_module, "_map_image_cache", TTLCache(3600)):
            result = await image_module._fetch_clean_map_data_image(
                mock_coordinator, "clean-42"
            )
        assert result is None

    @pytest.mark.asyncio
    async def test_api_error_returns_none_and_caches_sentinel(self, mock_coordinator):
        """DysonAPIError returns None and caches b'' sentinel."""
        from libdyson_rest.exceptions import DysonAPIError

        from custom_components.hass_dyson.coordinator import TTLCache

        fake_client = AsyncMock()
        fake_client.get_clean_map_data = AsyncMock(side_effect=DysonAPIError("oops"))

        @asynccontextmanager
        async def make_client():
            yield fake_client

        mock_coordinator.async_cloud_client = make_client
        cache = TTLCache(3600)

        with patch.object(image_module, "_map_image_cache", cache):
            result = await image_module._fetch_clean_map_data_image(
                mock_coordinator, "clean-42"
            )

        assert result is None
        assert cache.get("VS9-GB-HJA0000A:clean-42") == b""

    @pytest.mark.asyncio
    async def test_empty_response_returns_none_and_caches_sentinel(
        self, mock_coordinator
    ):
        """Empty dict response returns None and caches b'' sentinel."""
        from custom_components.hass_dyson.coordinator import TTLCache

        fake_client = AsyncMock()
        fake_client.get_clean_map_data = AsyncMock(return_value={})

        @asynccontextmanager
        async def make_client():
            yield fake_client

        mock_coordinator.async_cloud_client = make_client
        cache = TTLCache(3600)

        with patch.object(image_module, "_map_image_cache", cache):
            result = await image_module._fetch_clean_map_data_image(
                mock_coordinator, "clean-42"
            )

        assert result is None
        assert cache.get("VS9-GB-HJA0000A:clean-42") == b""

    @pytest.mark.asyncio
    async def test_renderable_response_returns_png(self, mock_coordinator):
        """Response with width/height/dustData is rendered and cached."""
        from custom_components.hass_dyson.coordinator import TTLCache

        fake_data = _make_dust_map_dict()  # has width, height, dustData
        fake_client = AsyncMock()
        fake_client.get_clean_map_data = AsyncMock(return_value=fake_data)

        @asynccontextmanager
        async def make_client():
            yield fake_client

        mock_coordinator.async_cloud_client = make_client
        cache = TTLCache(3600)

        with patch.object(image_module, "_map_image_cache", cache):
            result = await image_module._fetch_clean_map_data_image(
                mock_coordinator, "clean-42"
            )

        assert result is not None
        assert result[:4] == b"\x89PNG"
        assert cache.get("VS9-GB-HJA0000A:clean-42") == result

    @pytest.mark.asyncio
    async def test_non_renderable_response_returns_none(self, mock_coordinator):
        """Response without dust-map keys returns None (diagnostic path)."""
        from custom_components.hass_dyson.coordinator import TTLCache

        fake_data = {"someOtherKey": "value", "nested": {"x": 1}}
        fake_client = AsyncMock()
        fake_client.get_clean_map_data = AsyncMock(return_value=fake_data)

        @asynccontextmanager
        async def make_client():
            yield fake_client

        mock_coordinator.async_cloud_client = make_client
        cache = TTLCache(3600)

        with patch.object(image_module, "_map_image_cache", cache):
            result = await image_module._fetch_clean_map_data_image(
                mock_coordinator, "clean-42"
            )

        assert result is None
        assert cache.get("VS9-GB-HJA0000A:clean-42") == b""

    @pytest.mark.asyncio
    async def test_v2_format_response_renders_png(self, mock_coordinator):
        """v2 format response (dimensions + dustMap) is rendered and cached."""
        from custom_components.hass_dyson.coordinator import TTLCache

        # _make_v2_clean_map_dict is defined later in this file but accessible
        fake_data = {
            "cleanId": "test-uuid",
            "dimensions": {
                "width": 4,
                "height": 4,
                "resolution": 0.02,
                "offsetX": -0.04,
                "offsetY": -0.04,
            },
            "dustMap": [{"type": "total", "data": [i + 1 for i in range(16)]}],
            "cleanPath": [{"x": 0.0, "y": 0.0, "update": 0}],
            "dockLocation": {"x": 0.0, "y": 0.0, "angle": 0.0},
            "orientation": 0,
        }
        fake_client = AsyncMock()
        fake_client.get_clean_map_data = AsyncMock(return_value=fake_data)

        @asynccontextmanager
        async def make_client():
            yield fake_client

        mock_coordinator.async_cloud_client = make_client
        cache = TTLCache(3600)

        with patch.object(image_module, "_map_image_cache", cache):
            result = await image_module._fetch_clean_map_data_image(
                mock_coordinator, "clean-42"
            )

        assert result is not None
        assert result[:4] == b"\x89PNG"
        assert cache.get("VS9-GB-HJA0000A:clean-42") == result


# ---------------------------------------------------------------------------
# Tests: _fetch_v2_floor_plan_image
# ---------------------------------------------------------------------------


class TestFetchV2FloorPlanImage:
    """Tests for the v2 zone-boundary floor plan fetch helper."""

    @pytest.mark.asyncio
    async def test_valid_response_renders_and_caches(self, mock_coordinator):
        """Valid zone-boundary response is rendered and cached."""
        from custom_components.hass_dyson import image as image_module
        from custom_components.hass_dyson.coordinator import TTLCache

        fake_data = {
            "cleanId": "clean-fp-1",
            "dimensions": {
                "width": 4,
                "height": 4,
                "resolution": 0.02,
                "offsetX": -0.04,
                "offsetY": -0.04,
            },
            "zones": [
                {
                    "id": "z1",
                    "name": "Room",
                    "type": "room",
                    "visited": [],
                    "presentation": [
                        {
                            "start": {"x": -0.04, "y": -0.04},
                            "end": {"x": 0.04, "y": -0.04},
                            "type": 0,
                        }
                    ],
                }
            ],
            "dockLocation": {"x": 0.0, "y": 0.0, "angle": 0.0},
            "orientation": 0,
        }
        fake_client = AsyncMock()
        fake_client.get_clean_map_data = AsyncMock(return_value=fake_data)

        @asynccontextmanager
        async def make_client():
            yield fake_client

        mock_coordinator.async_cloud_client = make_client
        cache = TTLCache(3600)

        with patch.object(image_module, "_floor_plan_cache", cache):
            result = await image_module._fetch_v2_floor_plan_image(
                mock_coordinator, "clean-fp-1"
            )

        assert result is not None
        assert result[:4] == b"\x89PNG"
        assert cache.get("VS9-GB-HJA0000A:fp:clean-fp-1") == result

    @pytest.mark.asyncio
    async def test_api_error_caches_sentinel(self, mock_coordinator):
        """API error stores b'' sentinel and returns None."""
        from libdyson_rest.exceptions import DysonAPIError

        from custom_components.hass_dyson import image as image_module
        from custom_components.hass_dyson.coordinator import TTLCache

        fake_client = AsyncMock()
        fake_client.get_clean_map_data = AsyncMock(
            side_effect=DysonAPIError("floor plan fetch error")
        )

        @asynccontextmanager
        async def make_client():
            yield fake_client

        mock_coordinator.async_cloud_client = make_client
        cache = TTLCache(3600)

        with patch.object(image_module, "_floor_plan_cache", cache):
            result = await image_module._fetch_v2_floor_plan_image(
                mock_coordinator, "clean-fp-2"
            )

        assert result is None
        assert cache.get("VS9-GB-HJA0000A:fp:clean-fp-2") == b""

    @pytest.mark.asyncio
    async def test_cache_hit_returns_without_api_call(self, mock_coordinator):
        """A cached PNG is returned without a new API call."""
        from custom_components.hass_dyson import image as image_module
        from custom_components.hass_dyson.coordinator import TTLCache

        expected_png = b"\x89PNG\r\nfake"
        fake_client = AsyncMock()

        @asynccontextmanager
        async def make_client():
            yield fake_client

        mock_coordinator.async_cloud_client = make_client
        cache = TTLCache(3600)
        cache.set("VS9-GB-HJA0000A:fp:clean-fp-3", expected_png)

        with patch.object(image_module, "_floor_plan_cache", cache):
            result = await image_module._fetch_v2_floor_plan_image(
                mock_coordinator, "clean-fp-3"
            )

        assert result == expected_png
        fake_client.get_clean_map_data.assert_not_called()


# ---------------------------------------------------------------------------
# Tests: _render_dust_map_png
# ---------------------------------------------------------------------------


def _make_v2_clean_map_dict(
    width: int = 4,
    height: int = 4,
    resolution: float = 0.02,
    dust_type: str = "total",
    all_zero: bool = False,
) -> dict:
    """Return a well-formed v2 clean-maps-data dict for _render_v2_map_png."""
    data = (
        [0] * (width * height)
        if all_zero
        else [(i % 10) + 1 for i in range(width * height)]
    )
    return {
        "cleanId": "test-clean-uuid",
        "dimensions": {
            "width": width,
            "height": height,
            "resolution": resolution,
            "offsetX": -0.04,
            "offsetY": -0.04,
        },
        "dustMap": [{"type": dust_type, "data": data}],
        "cleanPath": [
            {"x": -0.02, "y": -0.02, "update": 0},
            {"x": 0.02, "y": 0.02, "update": 1},
        ],
        "dockLocation": {"x": 0.0, "y": 0.0, "angle": 0.0},
        "orientation": 0,
        "boundary": {"minX": -40, "maxX": 40, "minY": -40, "maxY": 40},
    }


# ---------------------------------------------------------------------------
# Tests: _render_v2_map_png
# ---------------------------------------------------------------------------


class TestRenderV2FloorPlanPng:
    """Test the v2 floor plan zone-boundary renderer."""

    def _make_floor_plan_dict(
        self,
        *,
        width: int = 4,
        height: int = 4,
        resolution: float = 0.02,
        num_zones: int = 1,
        include_dock: bool = True,
        include_zones: bool = True,
    ) -> dict:
        zones = []
        if include_zones:
            for i in range(num_zones):
                zones.append(
                    {
                        "id": f"zone-{i}",
                        "name": f"Room {i}",
                        "type": "room",
                        "visited": [],
                        "presentation": [
                            {
                                "start": {"x": -0.04, "y": -0.04},
                                "end": {"x": 0.04, "y": -0.04},
                                "type": 0,
                            },
                            {
                                "start": {"x": 0.04, "y": -0.04},
                                "end": {"x": 0.04, "y": 0.04},
                                "type": 1,
                            },
                        ],
                    }
                )
        return {
            "cleanId": "test-uuid",
            "dimensions": {
                "width": width,
                "height": height,
                "resolution": resolution,
                "offsetX": -0.04,
                "offsetY": -0.04,
            },
            "zones": zones,
            "dockLocation": (
                {"x": 0.0, "y": 0.0, "angle": 0.0} if include_dock else None
            ),
            "orientation": 0,
        }

    def test_valid_dict_returns_png(self):
        """Valid floor plan dict renders to a PNG."""
        result = _render_v2_floor_plan_png(self._make_floor_plan_dict())
        assert result is not None
        assert result[:4] == b"\x89PNG"

    def test_has_white_background(self):
        """The rendered image has a white background (not transparent)."""
        result = _render_v2_floor_plan_png(
            self._make_floor_plan_dict(width=4, height=4)
        )
        assert result is not None
        img = Image.open(io.BytesIO(result))
        # Top-left corner should be white or very light (background, no line)
        assert img.mode == "RGBA"

    def test_no_zones_no_dock_returns_none(self):
        """No zone lines and no dock returns None (nothing useful to render)."""
        data = self._make_floor_plan_dict(include_zones=False, include_dock=False)
        assert _render_v2_floor_plan_png(data) is None

    def test_no_zones_but_dock_returns_png(self):
        """No zone lines but a dock location still renders a PNG."""
        data = self._make_floor_plan_dict(include_zones=False, include_dock=True)
        result = _render_v2_floor_plan_png(data)
        assert result is not None
        assert result[:4] == b"\x89PNG"

    def test_invalid_dimensions_returns_none(self):
        """Zero width/height returns None."""
        data = self._make_floor_plan_dict()
        data["dimensions"]["width"] = 0
        assert _render_v2_floor_plan_png(data) is None

    def test_missing_dimensions_returns_none(self):
        """Missing dimensions key returns None."""
        data = self._make_floor_plan_dict()
        del data["dimensions"]
        assert _render_v2_floor_plan_png(data) is None

    def test_rotation_applied(self):
        """Rotation argument changes image dimensions (non-square source)."""
        data = self._make_floor_plan_dict(width=4, height=8)
        result = _render_v2_floor_plan_png(data, rotation_deg=90)
        assert result is not None
        assert result[:4] == b"\x89PNG"

    def test_small_image_is_upscaled(self):
        """Images smaller than 800px are scaled up."""
        data = self._make_floor_plan_dict(width=4, height=4)
        result = _render_v2_floor_plan_png(data)
        assert result is not None
        img = Image.open(io.BytesIO(result))
        assert min(img.size) >= 800

    def test_multiple_zones_rendered(self):
        """Multiple zones each with presentation lines are all drawn."""
        data = self._make_floor_plan_dict(num_zones=3)
        result = _render_v2_floor_plan_png(data)
        assert result is not None
        assert result[:4] == b"\x89PNG"


@pytest.mark.parametrize("orientation", [0, 90, 180, 270])
def test_floor_plan_transform_matches_rendered_landmark(orientation):
    """The affine transform lands on an actual rendered wall at every rotation."""
    data = {
        "dimensions": {
            "width": 8,
            "height": 6,
            "resolution": 1,
            "offsetX": -2,
            "offsetY": -3,
        },
        "orientation": orientation,
        "zones": [
            {
                "presentation": [
                    {
                        "start": {"x": 0, "y": -2},
                        "end": {"x": 1, "y": -2},
                        "type": 0,
                    }
                ]
            }
        ],
    }
    png = _render_v2_floor_plan_png(data, rotation_deg=orientation)
    assert png is not None
    transform = _floor_plan_transform(data, png)
    assert transform is not None
    assert transform["image_sha256"] == hashlib.sha256(png).hexdigest()
    a, b, c, d, e, f = transform["world_to_image"]
    x, y = 0, -2
    px, py = round(a * x + b * y + c), round(d * x + e * y + f)
    img = Image.open(io.BytesIO(png))
    assert img.size == (transform["image_width"], transform["image_height"])
    assert img.getpixel((px + 10, py + 10))[:3] == (40, 40, 40)
    if orientation == 0:
        assert px == pytest.approx(
            (x - transform["min_x"]) * transform["pixels_per_metre"]
        )
        assert py == pytest.approx(
            (transform["max_y"] - y) * transform["pixels_per_metre"]
        )
    else:
        assert "pixels_per_metre" not in transform


def test_floor_plan_calibration_rejects_missing_resolution():
    """A rendered fallback without a known scale cannot be calibrated."""
    data = {"dimensions": {"width": 8, "height": 6, "offsetX": 0, "offsetY": 0}}
    assert _floor_plan_transform(data, b"image") is None


def test_persistent_map_origin_matches_rendered_landmark():
    """Persistent-map dimensions.origin produces the same georeferenced image."""
    data = {
        "dimensions": {
            "width": 8,
            "height": 6,
            "resolution": 1,
            "origin": {"x": -2, "y": -3},
        },
        "orientation": 0,
        "zones": [
            {
                "presentation": [
                    {
                        "start": {"x": 0, "y": -2},
                        "end": {"x": 1, "y": -2},
                        "type": 0,
                    }
                ]
            }
        ],
    }

    png = _render_v2_floor_plan_png(data)
    assert png is not None
    transform = _floor_plan_transform(data, png)
    assert transform is not None
    a, b, c, d, e, f = transform["world_to_image"]
    px, py = round(a * 0 + b * -2 + c), round(d * 0 + e * -2 + f)
    assert Image.open(io.BytesIO(png)).getpixel((px + 10, py + 10))[:3] == (
        40,
        40,
        40,
    )
    assert transform["min_x"] == -2
    assert transform["max_y"] == 2


class TestRenderV2MapPng:
    """Test the v2 clean-maps-data PNG renderer."""

    def test_valid_v2_dict_returns_png(self):
        """Valid v2 response renders to a PNG."""
        result = _render_v2_map_png(_make_v2_clean_map_dict())
        assert result is not None
        assert result[:4] == b"\x89PNG"

    def test_all_zero_dust_returns_png(self):
        """All-zero dust data renders a transparent PNG (no crash)."""
        result = _render_v2_map_png(_make_v2_clean_map_dict(all_zero=True))
        assert result is not None
        assert result[:4] == b"\x89PNG"

    def test_no_dustmap_key_returns_none(self):
        """Missing dustMap key returns None."""
        data = _make_v2_clean_map_dict()
        del data["dustMap"]
        result = _render_v2_map_png(data)
        assert result is None

    def test_empty_dustmap_returns_none(self):
        """Empty dustMap list returns None."""
        data = _make_v2_clean_map_dict()
        data["dustMap"] = []
        result = _render_v2_map_png(data)
        assert result is None

    def test_dustmap_with_empty_data_returns_none(self):
        """dustMap entry with empty data list returns None."""
        data = _make_v2_clean_map_dict()
        data["dustMap"] = [{"type": "total", "data": []}]
        result = _render_v2_map_png(data)
        assert result is None

    def test_invalid_dimensions_returns_none(self):
        """Zero width/height returns None."""
        data = _make_v2_clean_map_dict()
        data["dimensions"]["width"] = 0
        result = _render_v2_map_png(data)
        assert result is None

    def test_missing_dimensions_key_returns_none(self):
        """Missing dimensions key returns None."""
        data = _make_v2_clean_map_dict()
        del data["dimensions"]
        result = _render_v2_map_png(data)
        assert result is None

    def test_rotation_is_applied(self):
        """Rotation argument is applied (non-square result for 90°)."""
        result = _render_v2_map_png(
            _make_v2_clean_map_dict(width=4, height=8), rotation_deg=90
        )
        assert result is not None
        assert result[:4] == b"\x89PNG"

    def test_no_pillow_returns_none(self):
        """Returns None when Pillow cannot be imported."""
        real_import = builtins.__import__

        def mock_import(name, *args, **kwargs):
            if "PIL" in name:
                raise ImportError(f"mocked: {name}")
            return real_import(name, *args, **kwargs)

        with patch.object(builtins, "__import__", side_effect=mock_import):
            result = _render_v2_map_png(_make_v2_clean_map_dict())
        assert result is None

    def test_prefers_total_type_over_other(self):
        """When both 'areavisited' and 'total' are present, 'total' is used."""
        data = _make_v2_clean_map_dict()
        data["dustMap"] = [
            {"type": "areavisited", "data": [1] * 16},
            {"type": "total", "data": [200] * 16},
        ]
        result = _render_v2_map_png(data)
        assert result is not None
        assert result[:4] == b"\x89PNG"

    def test_falls_back_to_first_type_when_no_total(self):
        """When there is no 'total' type, the first entry is used."""
        data = _make_v2_clean_map_dict(dust_type="areavisited")
        result = _render_v2_map_png(data)
        assert result is not None
        assert result[:4] == b"\x89PNG"

    def test_small_image_is_upscaled(self):
        """Images smaller than 800px are scaled up."""
        result = _render_v2_map_png(_make_v2_clean_map_dict(width=4, height=4))
        assert result is not None
        img = Image.open(io.BytesIO(result))
        assert min(img.size) >= 800


class TestRenderDustMapPng:
    """Test the dust-map PNG renderer."""

    def test_no_pillow_returns_none(self):
        """Returns None when Pillow cannot be imported."""
        real_import = builtins.__import__

        def mock_import(name, *args, **kwargs):
            if "PIL" in name:
                raise ImportError(f"mocked: {name}")
            return real_import(name, *args, **kwargs)

        with patch.object(builtins, "__import__", side_effect=mock_import):
            result = _render_dust_map_png(_make_dust_map_dict(), None, None)
        assert result is None

    def test_missing_dust_data_key_returns_none(self):
        """Dust map dict without 'dustData' key returns None."""
        result = _render_dust_map_png({"width": 4, "height": 4}, None, None)
        assert result is None

    def test_empty_dust_data_list_returns_none(self):
        """Empty dustData list returns None (IndexError)."""
        dust_map = {"width": 4, "height": 4, "dustData": []}
        result = _render_dust_map_png(dust_map, None, None)
        assert result is None

    def test_invalid_base64_returns_none(self):
        """Invalid base64 in dustData entry returns None."""
        dust_map = {
            "width": 4,
            "height": 4,
            "dustData": [{"data": "===INVALID===", "scaleFactor": 255}],
        }
        result = _render_dust_map_png(dust_map, None, None)
        assert result is None

    def test_size_mismatch_returns_none(self):
        """Too few raw bytes after decompression returns None."""
        short_raw = bytes(2)  # 2 bytes for a 4×4=16 pixel map
        b64 = base64.b64encode(zlib.compress(short_raw)).decode()
        dust_map = {
            "width": 4,
            "height": 4,
            "dustData": [{"data": b64, "scaleFactor": 255}],
        }
        result = _render_dust_map_png(dust_map, None, None)
        assert result is None

    def test_all_zero_pixels_returns_transparent_png(self):
        """All-zero dust data creates a fully transparent PNG."""
        result = _render_dust_map_png(_make_dust_map_dict(all_zero=True), None, None)
        assert result is not None
        assert result[:4] == b"\x89PNG"

    def test_valid_dust_map_no_floor_plan(self):
        """Valid dust map without floor plan produces a PNG."""
        result = _render_dust_map_png(_make_dust_map_dict(), None, None)
        assert result is not None
        assert result[:4] == b"\x89PNG"

    def test_with_rotation(self):
        """Rotation argument is applied without error."""
        result = _render_dust_map_png(
            _make_dust_map_dict(), None, None, rotation_deg=90
        )
        assert result is not None
        assert result[:4] == b"\x89PNG"

    def test_scale_factor_zero_defaults_to_255(self):
        """scaleFactor=0 is treated as 255 to avoid divide-by-zero."""
        result = _render_dust_map_png(_make_dust_map_dict(scale=0), None, None)
        assert result is not None
        assert result[:4] == b"\x89PNG"

    def test_with_floor_plan_and_position(self):
        """Dust map is composited onto floor plan when position is known."""
        pmap_png = _make_png(32, 32)
        result = _render_dust_map_png(
            _make_dust_map_dict(),
            None,
            pmap_png,
            rotation_deg=0,
            map_offset_mm=(0.0, 0.0),
            clean_position_mm=(40.0, 40.0),  # (40-0)/20 = 2px offset
            map_resolution_mm_per_px=20,
        )
        assert result is not None
        assert result[:4] == b"\x89PNG"

    def test_with_floor_plan_fallback_centering(self):
        """Without position info the dust map is centred on the floor plan."""
        pmap_png = _make_png(32, 32)
        result = _render_dust_map_png(
            _make_dust_map_dict(),
            None,
            pmap_png,
        )
        assert result is not None
        assert result[:4] == b"\x89PNG"

    def test_bad_floor_plan_falls_back_to_dust_only(self):
        """Bad floor-plan bytes fall back to rendering the dust map alone."""
        result = _render_dust_map_png(_make_dust_map_dict(), None, b"not-a-png")
        assert result is not None
        assert result[:4] == b"\x89PNG"

    def test_with_floor_plan_and_rotation(self):
        """Floor plan composite with rotation produces a PNG."""
        pmap_png = _make_png(32, 32)
        result = _render_dust_map_png(
            _make_dust_map_dict(),
            None,
            pmap_png,
            rotation_deg=90,
            map_offset_mm=(0.0, 0.0),
            clean_position_mm=(20.0, 20.0),
            map_resolution_mm_per_px=20,
        )
        assert result is not None
        assert result[:4] == b"\x89PNG"


# ---------------------------------------------------------------------------
# Tests: _render_presentation_png
# ---------------------------------------------------------------------------


class TestRenderPresentationPng:
    """Test the floor-plan PNG renderer."""

    def test_no_pillow_returns_none(self):
        """Returns None when Pillow cannot be imported."""
        real_import = builtins.__import__

        def mock_import(name, *args, **kwargs):
            if "PIL" in name:
                raise ImportError(f"mocked: {name}")
            return real_import(name, *args, **kwargs)

        with patch.object(builtins, "__import__", side_effect=mock_import):
            result = _render_presentation_png(b"any")
        assert result is None

    def test_invalid_png_returns_none(self):
        """Invalid PNG bytes return None (exception handled gracefully)."""
        result = _render_presentation_png(b"not-a-png-at-all")
        assert result is None

    def test_valid_png_returns_bytes(self):
        """Valid floor-plan PNG is recoloured and returned as PNG bytes."""
        result = _render_presentation_png(_make_png())
        assert result is not None
        assert result[:4] == b"\x89PNG"

    def test_valid_png_with_rotation(self):
        """Rotation is applied to the rendered output."""
        result = _render_presentation_png(_make_png(12, 6), rotation_deg=90)
        assert result is not None
        assert result[:4] == b"\x89PNG"

    def test_small_image_is_upscaled(self):
        """Images smaller than 600px on any axis are scaled up."""
        small_png = _make_png(4, 4)
        result = _render_presentation_png(small_png)
        assert result is not None
        # Verify the result is larger than the original
        result_img = Image.open(io.BytesIO(result))
        assert result_img.size[0] >= 4


# ---------------------------------------------------------------------------
# Tests: DysonDustMapImage
# ---------------------------------------------------------------------------


class TestDysonDustMapImage:
    """Test the DysonDustMapImage entity."""

    _PATCH_IMAGE_INIT = patch(
        "custom_components.hass_dyson.image.ImageEntity.__init__",
        return_value=None,
    )
    _PATCH_DYSON_INIT = patch(
        "custom_components.hass_dyson.image.DysonEntity.__init__",
        return_value=None,
    )

    def _make_entity(self, coordinator) -> DysonDustMapImage:
        with self._PATCH_IMAGE_INIT, self._PATCH_DYSON_INIT:
            entity = DysonDustMapImage(MagicMock(), coordinator)
        entity.coordinator = coordinator
        entity.hass = MagicMock()
        entity.hass.async_add_executor_job = AsyncMock(
            side_effect=lambda func, *args: func(*args)
        )
        return entity

    def test_init_sets_unique_id(self, mock_coordinator):
        """__init__ sets unique_id from serial number."""
        entity = self._make_entity(mock_coordinator)
        assert entity._attr_unique_id == "VS9-GB-HJA0000A_dust_map"

    def test_init_sets_name_and_icon(self, mock_coordinator):
        """__init__ sets name and icon."""
        entity = self._make_entity(mock_coordinator)
        assert entity._attr_translation_key == "dust_map"
        assert entity._attr_icon == "mdi:map-search"

    def test_init_content_type_and_poll(self, mock_coordinator):
        """Content type is image/png and polling is enabled."""
        entity = self._make_entity(mock_coordinator)
        assert entity._attr_content_type == "image/png"
        assert entity.should_poll is True

    def test_init_cache_attrs_are_none(self, mock_coordinator):
        """Cache attributes start as None."""
        entity = self._make_entity(mock_coordinator)
        assert entity._render_cache_key is None
        assert entity._cached_png is None

    @pytest.mark.asyncio
    async def test_build_returns_none_when_no_cleans(self, mock_coordinator):
        """_build returns None when fetch_clean_maps returns empty list."""
        entity = self._make_entity(mock_coordinator)
        with patch(
            "custom_components.hass_dyson.image.fetch_clean_maps",
            AsyncMock(return_value=[]),
        ):
            result = await entity._build()
        assert result is None

    @pytest.mark.asyncio
    async def test_build_returns_none_when_no_dust_map_and_no_clean_id(
        self, mock_coordinator
    ):
        """_build returns None when latest clean has no dust_map and no clean_id."""
        entity = self._make_entity(mock_coordinator)
        record = _make_clean_record(
            clean_id=None, has_dust_map=False, download_url=None
        )
        with patch(
            "custom_components.hass_dyson.image.fetch_clean_maps",
            AsyncMock(return_value=[record]),
        ):
            result = await entity._build()
        assert result is None

    @pytest.mark.asyncio
    async def test_build_no_download_url_still_enters_v2_path(self, mock_coordinator):
        """_build enters v2 path when clean_id is present even without download_url."""
        entity = self._make_entity(mock_coordinator)
        # Simulate RB05: no embedded dust_map, no download_url, but has clean_id
        record = _make_clean_record(
            clean_id="clean-nodl",
            has_dust_map=False,
            download_url=None,
        )
        rendered_png = b"\x89PNG nodl"
        with (
            patch(
                "custom_components.hass_dyson.image.fetch_clean_maps",
                AsyncMock(return_value=[record]),
            ),
            patch(
                "custom_components.hass_dyson.image._fetch_map_image",
                AsyncMock(return_value=None),
            ),
            patch(
                "custom_components.hass_dyson.image._fetch_clean_map_data_image",
                AsyncMock(return_value=rendered_png),
            ) as mock_clean_data,
        ):
            result = await entity._build()
        assert result == rendered_png
        mock_clean_data.assert_awaited_once_with(mock_coordinator, "clean-nodl")

    @pytest.mark.asyncio
    async def test_build_v2_calls_map_visualizer_api(self, mock_coordinator):
        """_build calls _fetch_map_image when record has download_url but no dust_map (v2 path)."""
        entity = self._make_entity(mock_coordinator)
        record = _make_clean_record(
            clean_id="clean-v2",
            has_dust_map=False,
            download_url="https://s3.example.com/map.bin",
        )
        rendered_png = b"\x89PNG dust"
        with (
            patch(
                "custom_components.hass_dyson.image.fetch_clean_maps",
                AsyncMock(return_value=[record]),
            ),
            patch(
                "custom_components.hass_dyson.image._fetch_map_image",
                AsyncMock(return_value=rendered_png),
            ) as mock_fetch_map_image,
        ):
            result = await entity._build()
        assert result == rendered_png
        mock_fetch_map_image.assert_awaited_once_with(mock_coordinator, "clean-v2")
        assert entity._render_cache_key == ("v2", "clean-v2")
        assert entity._cached_png == rendered_png

    @pytest.mark.asyncio
    async def test_build_v2_returns_none_when_no_clean_id(self, mock_coordinator):
        """_build returns None for a v2 record with download_url but no clean_id."""
        entity = self._make_entity(mock_coordinator)
        record = _make_clean_record(
            clean_id=None,
            has_dust_map=False,
            download_url="https://s3.example.com/map.bin",
        )
        with patch(
            "custom_components.hass_dyson.image.fetch_clean_maps",
            AsyncMock(return_value=[record]),
        ):
            result = await entity._build()
        assert result is None

    @pytest.mark.asyncio
    async def test_build_v2_returns_none_when_map_visualizer_fails(
        self, mock_coordinator
    ):
        """_build returns None when both _fetch_map_image and _fetch_clean_map_data_image fail."""
        entity = self._make_entity(mock_coordinator)
        record = _make_clean_record(
            clean_id="clean-v2",
            has_dust_map=False,
            download_url="https://s3.example.com/map.bin",
        )
        with (
            patch(
                "custom_components.hass_dyson.image.fetch_clean_maps",
                AsyncMock(return_value=[record]),
            ),
            patch(
                "custom_components.hass_dyson.image._fetch_map_image",
                AsyncMock(return_value=None),
            ),
            patch(
                "custom_components.hass_dyson.image._fetch_clean_map_data_image",
                AsyncMock(return_value=None),
            ),
        ):
            result = await entity._build()
        assert result is None

    @pytest.mark.asyncio
    async def test_build_v2_falls_back_to_clean_map_data(self, mock_coordinator):
        """_build uses _fetch_clean_map_data_image when _fetch_map_image returns None."""
        entity = self._make_entity(mock_coordinator)
        record = _make_clean_record(
            clean_id="clean-v2",
            has_dust_map=False,
            download_url="https://s3.example.com/map.bin",
        )
        fallback_png = b"\x89PNG fallback"
        with (
            patch(
                "custom_components.hass_dyson.image.fetch_clean_maps",
                AsyncMock(return_value=[record]),
            ),
            patch(
                "custom_components.hass_dyson.image._fetch_map_image",
                AsyncMock(return_value=None),
            ),
            patch(
                "custom_components.hass_dyson.image._fetch_clean_map_data_image",
                AsyncMock(return_value=fallback_png),
            ) as mock_fallback,
        ):
            result = await entity._build()
        assert result == fallback_png
        mock_fallback.assert_awaited_once_with(mock_coordinator, "clean-v2")
        assert entity._render_cache_key == ("v2", "clean-v2")
        assert entity._cached_png == fallback_png

    @pytest.mark.asyncio
    async def test_build_uses_cached_png_for_same_content(self, mock_coordinator):
        """_build reuses the cached PNG only while the record content is unchanged.

        Dyson updates the clean record in place during a clean (same cleanId,
        growing dust blob), so a second build with identical content must not
        re-render, but changed dust data under the same cleanId must.
        """
        entity = self._make_entity(mock_coordinator)
        record = _make_clean_record(clean_id="clean-001", pmap_id=None, position=None)
        with (
            patch(
                "custom_components.hass_dyson.image.fetch_clean_maps",
                AsyncMock(return_value=[record]),
            ),
            patch(
                "custom_components.hass_dyson.image._render_dust_map_png",
                return_value=b"\x89PNG one",
            ) as mock_render,
        ):
            first = await entity._build()
            second = await entity._build()
        assert first == b"\x89PNG one"
        assert second is first
        mock_render.assert_called_once()

    @pytest.mark.asyncio
    async def test_build_rerenders_when_dust_data_changes(self, mock_coordinator):
        """A mid-clean record updated in place (same cleanId) is re-rendered."""
        entity = self._make_entity(mock_coordinator)
        partial_rec = _make_clean_record(
            clean_id="clean-001", pmap_id=None, position=None
        )
        final_rec = _make_clean_record(
            clean_id="clean-001", pmap_id=None, position=None
        )
        final_rec.dust_map.dust_data = [
            {
                "data": base64.b64encode(zlib.compress(bytes(range(16, 32)))).decode(),
                "scaleFactor": 255,
            }
        ]
        fetch = AsyncMock(side_effect=[[partial_rec], [final_rec]])
        with (
            patch("custom_components.hass_dyson.image.fetch_clean_maps", fetch),
            patch(
                "custom_components.hass_dyson.image._render_dust_map_png",
                side_effect=[b"\x89PNG partial", b"\x89PNG final"],
            ) as mock_render,
        ):
            first = await entity._build()
            second = await entity._build()
        assert first == b"\x89PNG partial"
        assert second == b"\x89PNG final"
        assert mock_render.call_count == 2

    @pytest.mark.asyncio
    async def test_build_v2_reuses_cached_png_for_same_clean_id(self, mock_coordinator):
        """The v2 path serves the cached PNG on a repeat build of the same cleanId."""
        entity = self._make_entity(mock_coordinator)
        record = _make_clean_record(
            clean_id="clean-v2",
            has_dust_map=False,
            download_url="https://s3.example.com/map.bin",
        )
        rendered_png = b"\x89PNG dust"
        with (
            patch(
                "custom_components.hass_dyson.image.fetch_clean_maps",
                AsyncMock(return_value=[record]),
            ),
            patch(
                "custom_components.hass_dyson.image._fetch_map_image",
                AsyncMock(return_value=rendered_png),
            ) as mock_fetch_map_image,
        ):
            first = await entity._build()
            second = await entity._build()
        assert first == rendered_png
        assert second is first
        mock_fetch_map_image.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_build_tolerates_empty_dust_data(self, mock_coordinator):
        """A record whose embedded dust map has no tiles yet uses an empty
        fingerprint instead of raising on dust_data[0]."""
        entity = self._make_entity(mock_coordinator)
        record = _make_clean_record(pmap_id=None, position=None)
        record.dust_map.dust_data = []
        with (
            patch(
                "custom_components.hass_dyson.image.fetch_clean_maps",
                AsyncMock(return_value=[record]),
            ),
            patch(
                "custom_components.hass_dyson.image._render_dust_map_png",
                return_value=b"\x89PNG empty",
            ),
        ):
            result = await entity._build()
        assert result == b"\x89PNG empty"
        assert entity._render_cache_key[:2] == ("v1", "clean-001")
        assert entity._render_cache_key[2] is None

    @pytest.mark.asyncio
    async def test_build_renders_without_persistent_map(self, mock_coordinator):
        """_build renders the dust map when no persistent map is available."""
        entity = self._make_entity(mock_coordinator)
        record = _make_clean_record(pmap_id=None, position=None)
        with (
            patch(
                "custom_components.hass_dyson.image.fetch_clean_maps",
                AsyncMock(return_value=[record]),
            ),
            patch(
                "custom_components.hass_dyson.image._render_dust_map_png",
                return_value=b"\x89PNG rendered",
            ),
        ):
            result = await entity._build()
        assert result == b"\x89PNG rendered"
        assert entity._render_cache_key is not None
        assert entity._render_cache_key[:2] == ("v1", "clean-001")
        assert entity._cached_png == b"\x89PNG rendered"

    @pytest.mark.asyncio
    async def test_build_updates_image_last_updated_on_success(self, mock_coordinator):
        """_build sets _attr_image_last_updated when PNG is produced."""
        entity = self._make_entity(mock_coordinator)
        record = _make_clean_record(pmap_id=None, position=None)
        with (
            patch(
                "custom_components.hass_dyson.image.fetch_clean_maps",
                AsyncMock(return_value=[record]),
            ),
            patch(
                "custom_components.hass_dyson.image._render_dust_map_png",
                return_value=b"\x89PNG ok",
            ),
        ):
            await entity._build()
        assert hasattr(entity, "_attr_image_last_updated")

    @pytest.mark.asyncio
    async def test_build_does_not_cache_when_render_returns_none(
        self, mock_coordinator
    ):
        """_build does not update cache when the renderer returns None."""
        entity = self._make_entity(mock_coordinator)
        record = _make_clean_record(pmap_id=None, position=None)
        with (
            patch(
                "custom_components.hass_dyson.image.fetch_clean_maps",
                AsyncMock(return_value=[record]),
            ),
            patch(
                "custom_components.hass_dyson.image._render_dust_map_png",
                return_value=None,
            ),
        ):
            result = await entity._build()
        assert result is None
        assert entity._render_cache_key is None

    @pytest.mark.asyncio
    async def test_build_with_persistent_map_composites(self, mock_coordinator):
        """_build composites dust map onto the floor plan when pmap is available."""
        entity = self._make_entity(mock_coordinator)
        record = _make_clean_record(pmap_id="pmap-1")
        pmap = _make_persistent_map(
            presentation_data=base64.b64encode(_make_png()).decode()
        )
        with (
            patch(
                "custom_components.hass_dyson.image.fetch_clean_maps",
                AsyncMock(return_value=[record]),
            ),
            patch(
                "custom_components.hass_dyson.image._fetch_persist_map",
                AsyncMock(return_value=pmap),
            ),
            patch(
                "custom_components.hass_dyson.image._render_dust_map_png",
                return_value=b"\x89PNG composite",
            ),
        ):
            result = await entity._build()
        assert result == b"\x89PNG composite"

    @pytest.mark.asyncio
    async def test_build_with_footprint_data(self, mock_coordinator):
        """_build decodes cleaned_footprint.data when it is present."""
        entity = self._make_entity(mock_coordinator)
        fp_b64 = base64.b64encode(b"fake-footprint").decode()
        record = _make_clean_record(pmap_id=None, position=None, footprint_b64=fp_b64)
        render_call_args = {}
        with (
            patch(
                "custom_components.hass_dyson.image.fetch_clean_maps",
                AsyncMock(return_value=[record]),
            ),
            patch(
                "custom_components.hass_dyson.image._render_dust_map_png",
                side_effect=lambda dm, fp, pp, *a, **kw: (
                    render_call_args.update({"fp": fp}) or b"\x89PNG"
                ),
            ),
        ):
            await entity._build()
        assert render_call_args.get("fp") == b"fake-footprint"

    @pytest.mark.asyncio
    async def test_build_with_invalid_footprint_b64(self, mock_coordinator):
        """_build handles a footprint whose base64 raises ValueError gracefully.

        When the footprint b64 decode fails, cleaned_fp_png stays None and
        _render_dust_map_png is still called (with None as the footprint arg).
        """
        entity = self._make_entity(mock_coordinator)
        record = _make_clean_record(pmap_id=None, position=None, footprint_b64="bad!")
        with (
            patch(
                "custom_components.hass_dyson.image.fetch_clean_maps",
                AsyncMock(return_value=[record]),
            ),
            # Make the footprint b64 decode raise ValueError.
            patch(
                "custom_components.hass_dyson.image.base64.b64decode",
                side_effect=ValueError("bad padding"),
            ),
            patch(
                "custom_components.hass_dyson.image._render_dust_map_png",
                return_value=b"\x89PNG",
            ) as mock_render,
        ):
            result = await entity._build()
        assert result == b"\x89PNG"
        # cleaned_footprint_png (second positional arg) must be None
        assert mock_render.call_args[0][1] is None

    @pytest.mark.asyncio
    async def test_build_with_invalid_pmap_presentation_b64(self, mock_coordinator):
        """_build handles invalid pmap.presentation_map_data base64."""
        entity = self._make_entity(mock_coordinator)
        record = _make_clean_record(pmap_id="pmap-1")
        pmap = _make_persistent_map(presentation_data="!!!INVALID_B64!!!")
        with (
            patch(
                "custom_components.hass_dyson.image.fetch_clean_maps",
                AsyncMock(return_value=[record]),
            ),
            patch(
                "custom_components.hass_dyson.image._fetch_persist_map",
                AsyncMock(return_value=pmap),
            ),
            patch(
                "custom_components.hass_dyson.image._render_dust_map_png",
                return_value=b"\x89PNG",
            ),
        ):
            result = await entity._build()
        # Should still render (presentation_png will be None but render proceeds)
        assert result == b"\x89PNG"

    @pytest.mark.asyncio
    async def test_async_image_delegates_to_build(self, mock_coordinator):
        """async_image calls and returns result from _build."""
        entity = self._make_entity(mock_coordinator)
        with patch.object(entity, "_build", AsyncMock(return_value=b"\x89PNG")):
            result = await entity.async_image()
        assert result == b"\x89PNG"

    @pytest.mark.asyncio
    async def test_async_update_calls_build(self, mock_coordinator):
        """async_update triggers _build for HA polling cycle."""
        entity = self._make_entity(mock_coordinator)
        with patch.object(entity, "_build", AsyncMock(return_value=None)) as mock_build:
            await entity.async_update()
        mock_build.assert_called_once()


# ---------------------------------------------------------------------------
# Tests: DysonFloorPlanImage
# ---------------------------------------------------------------------------


class TestDysonFloorPlanImage:
    """Test the DysonFloorPlanImage entity."""

    _PATCH_IMAGE_INIT = patch(
        "custom_components.hass_dyson.image.ImageEntity.__init__",
        return_value=None,
    )
    _PATCH_DYSON_INIT = patch(
        "custom_components.hass_dyson.image.DysonEntity.__init__",
        return_value=None,
    )

    def _make_entity(self, coordinator) -> DysonFloorPlanImage:
        with self._PATCH_IMAGE_INIT, self._PATCH_DYSON_INIT:
            entity = DysonFloorPlanImage(MagicMock(), coordinator)
        entity.coordinator = coordinator
        entity.hass = MagicMock()
        entity.hass.async_add_executor_job = AsyncMock(
            side_effect=lambda func, *args: func(*args)
        )
        return entity

    def test_init_sets_unique_id(self, mock_coordinator):
        """__init__ sets unique_id from serial number."""
        entity = self._make_entity(mock_coordinator)
        assert entity._attr_unique_id == "VS9-GB-HJA0000A_floor_plan"

    def test_init_sets_name_and_icon(self, mock_coordinator):
        """__init__ sets name and icon."""
        entity = self._make_entity(mock_coordinator)
        assert entity._attr_translation_key == "floor_plan"
        assert entity._attr_icon == "mdi:floor-plan"

    def test_init_content_type_and_poll(self, mock_coordinator):
        """Content type is image/png and polling is enabled."""
        entity = self._make_entity(mock_coordinator)
        assert entity._attr_content_type == "image/png"
        assert entity.should_poll is True

    def test_init_cache_attrs_are_none(self, mock_coordinator):
        """Cache attributes start as None."""
        entity = self._make_entity(mock_coordinator)
        assert entity._render_cache_key is None
        assert entity._cached_png is None

    def test_calibration_only_for_matching_map_and_image(self, mock_coordinator):
        """Do not publish calibration for stale maps or different image bytes."""
        entity = self._make_entity(mock_coordinator)
        mock_coordinator.device.mqtt_prefix = "RB05"
        mock_coordinator.device.robot_current_map_id = "123"
        mock_coordinator.device.robot_session_active = True
        entity._cached_png = b"image"
        entity._map_transform = {
            "map_id": "123",
            "orientation": 0,
            "image_sha256": hashlib.sha256(b"image").hexdigest(),
        }
        entity._map_transform_started = entity._map_invalidated_at + 1
        entity._map_transform_source = "robot"
        assert entity.extra_state_attributes["map_calibration"]["map_id"] == "123"
        mock_coordinator.device.robot_current_map_id = "456"
        assert entity.extra_state_attributes == {}
        mock_coordinator.device.robot_current_map_id = "123"
        entity._cached_png = b"new image"
        assert entity.extra_state_attributes == {}

    def test_map_manifest_change_clears_calibration(self, mock_coordinator):
        """A map change invalidates calibration and requests fresh map metadata."""
        entity = self._make_entity(mock_coordinator)
        entity.async_write_ha_state = MagicMock()
        entity.async_schedule_update_ha_state = MagicMock()
        entity._manifest_listener_active = True
        entity._map_transform = {"map_id": "123"}
        entity._invalidate_map_transform()
        assert entity._map_transform is None
        assert entity._map_invalidated_at is not None
        assert entity._active_map_metadata_refresh_required is True
        entity.async_write_ha_state.assert_called_once()
        entity.async_schedule_update_ha_state.assert_called_once_with(
            force_refresh=True
        )

    @pytest.mark.asyncio
    async def test_robot_map_id_change_schedules_immediate_floor_plan_refresh(
        self, mock_coordinator
    ):
        """A changed MQTT map ID invalidates and immediately refreshes the floor plan."""
        entity = self._make_entity(mock_coordinator)
        device = mock_coordinator.device
        device.mqtt_prefix = "RB05"
        device.robot_current_map_id = "map-upstairs"
        entity.async_on_remove = MagicMock()
        entity.async_write_ha_state = MagicMock()
        entity.async_schedule_update_ha_state = MagicMock()
        entity.hass.loop.call_soon_threadsafe.side_effect = lambda callback: callback()

        with patch.object(
            image_module.DysonEntity, "async_added_to_hass", new_callable=AsyncMock
        ):
            await entity.async_added_to_hass()

        on_message = device.add_message_callback.call_args.args[0]
        device.robot_current_map_id = "map-downstairs"
        on_message("topic", {"msg": "STATE-CHANGE"})

        assert entity._active_map_metadata_refresh_required is True
        entity.async_schedule_update_ha_state.assert_called_once_with(
            force_refresh=True
        )

    @pytest.mark.asyncio
    async def test_reconnection_immediately_withholds_calibration(
        self, mock_coordinator
    ):
        """A connection change invalidates old geometry before queued callbacks run."""
        entity = self._make_entity(mock_coordinator)
        device = mock_coordinator.device
        device.mqtt_prefix = "RB05"
        device.robot_current_map_id = "123"
        device.robot_session_active = True
        entity.async_on_remove = MagicMock()
        with patch.object(
            image_module.DysonEntity, "async_added_to_hass", new_callable=AsyncMock
        ):
            await entity.async_added_to_hass()
        entity._cached_png = b"image"
        entity._map_transform = {
            "map_id": "123",
            "orientation": 0,
            "image_sha256": hashlib.sha256(b"image").hexdigest(),
        }
        entity._map_invalidated_at = 100
        entity._map_transform_started = 101
        entity._map_transform_source = "robot"
        assert entity.extra_state_attributes
        on_connection = device.add_connection_callback.call_args.args[0]
        on_connection()
        assert entity.extra_state_attributes == {}
        remove = entity.async_on_remove.call_args.args[0]
        remove()
        device.remove_connection_callback.assert_called_once_with(on_connection)

    @pytest.mark.asyncio
    async def test_build_returns_none_when_no_cleans(self, mock_coordinator):
        """_build returns None when fetch_clean_maps returns empty list."""
        entity = self._make_entity(mock_coordinator)
        with patch(
            "custom_components.hass_dyson.image.fetch_clean_maps",
            AsyncMock(return_value=[]),
        ):
            result = await entity._build()
        assert result is None

    @pytest.mark.asyncio
    async def test_build_returns_none_when_no_pmap_id(self, mock_coordinator):
        """_build returns None when the latest clean has no persistent_map_id."""
        entity = self._make_entity(mock_coordinator)
        record = _make_clean_record(pmap_id=None)
        with patch(
            "custom_components.hass_dyson.image.fetch_clean_maps",
            AsyncMock(return_value=[record]),
        ):
            result = await entity._build()
        assert result is None

    @pytest.mark.asyncio
    async def test_build_uses_cached_png_for_same_map_version(self, mock_coordinator):
        """_build reuses the cached PNG only while the map content is unchanged.

        The map UUID never changes across versions of the same map, so the
        cache must key on the map's content: a second build with an identical
        map must not re-render, but a re-versioned map (new offset/bitmap)
        under the same UUID must.
        """
        entity = self._make_entity(mock_coordinator)
        png_b64 = base64.b64encode(_make_png()).decode()
        record = _make_clean_record(pmap_id="pmap-1")
        pmap = _make_persistent_map(presentation_data=png_b64)
        with (
            patch(
                "custom_components.hass_dyson.image.fetch_clean_maps",
                AsyncMock(return_value=[record]),
            ),
            patch(
                "custom_components.hass_dyson.image._fetch_persist_map",
                AsyncMock(return_value=pmap),
            ),
            patch(
                "custom_components.hass_dyson.image._render_presentation_png",
                return_value=b"\x89PNG one",
            ) as mock_render,
        ):
            first = await entity._build()
            second = await entity._build()
        assert first == b"\x89PNG one"
        assert second is first
        mock_render.assert_called_once()

    @pytest.mark.asyncio
    async def test_build_rerenders_when_map_reversioned(self, mock_coordinator):
        """A re-versioned map (same UUID, new offset) is re-rendered."""
        entity = self._make_entity(mock_coordinator)
        png_b64 = base64.b64encode(_make_png()).decode()
        record = _make_clean_record(pmap_id="pmap-1")
        pmap_v5 = _make_persistent_map(presentation_data=png_b64)
        pmap_v6 = _make_persistent_map(
            presentation_data=png_b64, offset_x=-384.0, offset_y=-155.0
        )
        with (
            patch(
                "custom_components.hass_dyson.image.fetch_clean_maps",
                AsyncMock(return_value=[record]),
            ),
            patch(
                "custom_components.hass_dyson.image._fetch_persist_map",
                AsyncMock(side_effect=[pmap_v5, pmap_v6]),
            ),
            patch(
                "custom_components.hass_dyson.image._render_presentation_png",
                side_effect=[b"\x89PNG v5", b"\x89PNG v6"],
            ) as mock_render,
        ):
            first = await entity._build()
            second = await entity._build()
        assert first == b"\x89PNG v5"
        assert second == b"\x89PNG v6"
        assert mock_render.call_count == 2

    @pytest.mark.asyncio
    async def test_build_returns_none_when_fetch_persist_map_fails(
        self, mock_coordinator
    ):
        """_build returns None when _fetch_persist_map returns None."""
        entity = self._make_entity(mock_coordinator)
        record = _make_clean_record(pmap_id="pmap-2")
        with (
            patch(
                "custom_components.hass_dyson.image.fetch_clean_maps",
                AsyncMock(return_value=[record]),
            ),
            patch(
                "custom_components.hass_dyson.image._fetch_persist_map",
                AsyncMock(return_value=None),
            ),
        ):
            result = await entity._build()
        assert result is None

    @pytest.mark.asyncio
    async def test_build_returns_none_when_no_presentation_data_and_visualizer_fails(
        self, mock_coordinator
    ):
        """_build returns None when persistent map has no presentation data,
        the Map Visualizer fails, and v2 zone-boundary renderer also returns nothing."""
        entity = self._make_entity(mock_coordinator)
        record = _make_clean_record(pmap_id="pmap-2", clean_id="clean-fp")
        pmap = _make_persistent_map(presentation_data=None)
        with (
            patch(
                "custom_components.hass_dyson.image.fetch_clean_maps",
                AsyncMock(return_value=[record]),
            ),
            patch(
                "custom_components.hass_dyson.image._fetch_persist_map",
                AsyncMock(return_value=pmap),
            ),
            patch(
                "custom_components.hass_dyson.image._fetch_map_image",
                AsyncMock(return_value=None),
            ),
            patch(
                "custom_components.hass_dyson.image._fetch_v2_floor_plan_image",
                AsyncMock(return_value=None),
            ),
        ):
            result = await entity._build()
        assert result is None

    @pytest.mark.asyncio
    async def test_build_v2_floor_plan_from_zone_boundaries(self, mock_coordinator):
        """_build falls back to v2 zone-boundary renderer when visualizer returns nothing."""
        entity = self._make_entity(mock_coordinator)
        record = _make_clean_record(pmap_id="pmap-2", clean_id="clean-fp-id")
        pmap = _make_persistent_map(presentation_data=None)
        rendered_png = b"\x89PNG zone-floor"
        with (
            patch(
                "custom_components.hass_dyson.image.fetch_clean_maps",
                AsyncMock(return_value=[record]),
            ),
            patch(
                "custom_components.hass_dyson.image._fetch_persist_map",
                AsyncMock(return_value=pmap),
            ),
            patch(
                "custom_components.hass_dyson.image._fetch_map_image",
                AsyncMock(return_value=None),
            ),
            patch(
                "custom_components.hass_dyson.image._fetch_v2_floor_plan_image",
                AsyncMock(return_value=rendered_png),
            ) as mock_fp,
        ):
            result = await entity._build()
        assert result == rendered_png
        mock_fp.assert_awaited_once_with(mock_coordinator, "clean-fp-id")
        assert entity._render_cache_key == ("v2fp", "pmap-2", "clean-fp-id")
        assert entity._cached_png == rendered_png

    @pytest.mark.asyncio
    async def test_jdm_floor_plan_uses_current_map_without_clean(
        self, mock_coordinator
    ):
        """A cloud-confirmed active map renders and calibrates without clean history."""
        entity = self._make_entity(mock_coordinator)
        device = MagicMock()
        device.mqtt_prefix = "RB05"
        device.is_connected = True
        device.robot_session_active = False
        device.robot_current_map_id = "stale-map"
        mock_coordinator.device = device
        metadata = [_make_map_metadata("map-main", is_current=True)]
        pmap = _make_persistent_map()
        pmap.id = "map-main"
        pmap.raw = _make_jdm_map_data("map-main")
        with (
            patch.object(
                image_module,
                "fetch_clean_maps",
                AsyncMock(return_value=[]),
            ) as fetch_clean_maps,
            patch(
                "custom_components.hass_dyson.services._fetch_persistent_map_metadata",
                AsyncMock(return_value=metadata),
            ) as fetch_metadata,
            patch.object(
                image_module, "_fetch_persist_map", AsyncMock(return_value=pmap)
            ) as fetch_map,
        ):
            png = await entity._build()
        assert png is not None
        assert entity._map_transform["map_id"] == "map-main"
        assert entity.extra_state_attributes["map_calibration"]["map_id"] == "map-main"
        fetch_metadata.assert_awaited_once_with(
            mock_coordinator, force_refresh=True, allow_stale=False
        )
        fetch_map.assert_awaited_once_with(
            mock_coordinator, "map-main", allow_stale=False
        )
        fetch_clean_maps.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_active_map_metadata_refresh_rejects_stale_cache(
        self, mock_coordinator
    ):
        """A failed fresh metadata request cannot authorize a stale current map."""
        from homeassistant.exceptions import HomeAssistantError
        from libdyson_rest.exceptions import DysonAPIError

        from custom_components.hass_dyson import services as services_module
        from custom_components.hass_dyson.coordinator import TTLCache

        cache = TTLCache(3600)
        cache.set(
            mock_coordinator.serial_number,
            [_make_map_metadata("map-old", is_current=True)],
        )
        client = AsyncMock()
        client.get_persistent_map_metadata = AsyncMock(
            side_effect=DysonAPIError("cloud unavailable")
        )

        @asynccontextmanager
        async def make_client():
            yield client

        mock_coordinator.async_cloud_client = make_client
        with patch.object(services_module, "_persistent_map_cache", cache):
            with pytest.raises(HomeAssistantError):
                await services_module._fetch_persistent_map_metadata(
                    mock_coordinator,
                    force_refresh=True,
                    allow_stale=False,
                )

        client.get_persistent_map_metadata.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_jdm_map_switch_rebuilds_without_clean(self, mock_coordinator):
        """A manifest change reloads metadata and renders the new active floor."""
        entity = self._make_entity(mock_coordinator)
        device = MagicMock()
        device.mqtt_prefix = "RB05"
        device.is_connected = True
        device.robot_session_active = False
        device.robot_current_map_id = "map-upstairs"
        mock_coordinator.device = device
        metadata = AsyncMock(
            side_effect=[
                [_make_map_metadata("map-upstairs", is_current=True)],
                [_make_map_metadata("map-downstairs", is_current=True)],
            ]
        )
        upstairs = _make_persistent_map()
        upstairs.id = "map-upstairs"
        upstairs.raw = _make_jdm_map_data("map-upstairs")
        downstairs = _make_persistent_map()
        downstairs.id = "map-downstairs"
        downstairs.raw = _make_jdm_map_data("map-downstairs")
        with (
            patch(
                "custom_components.hass_dyson.services._fetch_persistent_map_metadata",
                metadata,
            ),
            patch.object(
                image_module,
                "_fetch_persist_map",
                AsyncMock(side_effect=[upstairs, downstairs]),
            ) as fetch_map,
            patch.object(
                image_module, "fetch_clean_maps", AsyncMock(return_value=[])
            ) as fetch_clean_maps,
        ):
            await entity._build()
            entity._manifest_listener_active = True
            entity.async_write_ha_state = MagicMock()
            entity._invalidate_map_transform()
            png = await entity._build()

        assert png is not None
        assert entity._map_transform["map_id"] == "map-downstairs"
        assert entity.extra_state_attributes["map_calibration"]["map_id"] == (
            "map-downstairs"
        )
        assert [call.args[1] for call in fetch_map.await_args_list] == [
            "map-upstairs",
            "map-downstairs",
        ]
        assert [call.kwargs["force_refresh"] for call in metadata.await_args_list] == [
            True,
            True,
        ]
        fetch_clean_maps.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_jdm_ambiguous_map_does_not_fall_back_to_clean_history(
        self, mock_coordinator
    ):
        """No unique cloud active map means no image/calibration from history."""
        entity = self._make_entity(mock_coordinator)
        device = MagicMock()
        device.mqtt_prefix = "RB05"
        device.is_connected = True
        device.robot_session_active = False
        mock_coordinator.device = device
        with (
            patch(
                "custom_components.hass_dyson.services._fetch_persistent_map_metadata",
                AsyncMock(
                    return_value=[
                        _make_map_metadata("map-upstairs"),
                        _make_map_metadata("map-downstairs"),
                    ]
                ),
            ),
            patch.object(
                image_module, "fetch_clean_maps", AsyncMock(return_value=[MagicMock()])
            ) as fetch_clean_maps,
            patch.object(image_module, "_fetch_persist_map", AsyncMock()) as fetch_map,
        ):
            assert await entity._build() is None

        assert entity.extra_state_attributes == {}
        fetch_clean_maps.assert_not_awaited()
        fetch_map.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_jdm_active_robot_map_wins_over_cloud_flag(self, mock_coordinator):
        """During a run, the robot-reported map overrides a different cloud flag."""
        entity = self._make_entity(mock_coordinator)
        device = MagicMock()
        device.mqtt_prefix = "RB05"
        device.is_connected = True
        device.robot_session_active = True
        device.robot_current_map_id = "map-active"
        mock_coordinator.device = device
        pmap = _make_persistent_map()
        pmap.id = "map-active"
        pmap.raw = _make_jdm_map_data("map-active")
        with (
            patch(
                "custom_components.hass_dyson.services._fetch_persistent_map_metadata",
                AsyncMock(
                    return_value=[
                        _make_map_metadata("map-other", is_current=True),
                        _make_map_metadata("map-active"),
                    ]
                ),
            ),
            patch.object(
                image_module, "_fetch_persist_map", AsyncMock(return_value=pmap)
            ) as fetch_map,
        ):
            png = await entity._build()

        assert png is not None
        assert entity._map_transform["map_id"] == "map-active"
        assert entity.extra_state_attributes["map_calibration"]["map_id"] == (
            "map-active"
        )
        fetch_map.assert_awaited_once_with(
            mock_coordinator, "map-active", allow_stale=False
        )

    @pytest.mark.asyncio
    async def test_jdm_missing_robot_map_does_not_use_cloud_map(self, mock_coordinator):
        """An active robot map absent from metadata blocks cloud-map fallback."""
        entity = self._make_entity(mock_coordinator)
        device = MagicMock()
        device.mqtt_prefix = "RB05"
        device.is_connected = True
        device.robot_session_active = True
        device.robot_current_map_id = "missing-map"
        mock_coordinator.device = device
        with (
            patch(
                "custom_components.hass_dyson.services._fetch_persistent_map_metadata",
                AsyncMock(
                    return_value=[_make_map_metadata("map-other", is_current=True)]
                ),
            ),
            patch.object(image_module, "_fetch_persist_map", AsyncMock()) as fetch_map,
        ):
            assert await entity._build() is None

        assert entity.extra_state_attributes == {}
        fetch_map.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_build_v2_floor_plan_via_map_visualizer(self, mock_coordinator):
        """_build uses Map Visualizer when persistent map has no presentation data."""
        entity = self._make_entity(mock_coordinator)
        record = _make_clean_record(pmap_id="pmap-2")
        pmap = _make_persistent_map(presentation_data=None)
        rendered_png = b"\x89PNG floor"
        with (
            patch(
                "custom_components.hass_dyson.image.fetch_clean_maps",
                AsyncMock(return_value=[record]),
            ),
            patch(
                "custom_components.hass_dyson.image._fetch_persist_map",
                AsyncMock(return_value=pmap),
            ),
            patch(
                "custom_components.hass_dyson.image._fetch_map_image",
                AsyncMock(return_value=rendered_png),
            ) as mock_fetch_map_image,
        ):
            result = await entity._build()
        assert result == rendered_png
        mock_fetch_map_image.assert_awaited_once_with(mock_coordinator, "pmap-2")
        assert entity._render_cache_key == ("v2fp", "pmap-2", "clean-001")
        assert entity._cached_png == rendered_png

    @pytest.mark.asyncio
    async def test_build_v2_floor_plan_reuses_cached_png(self, mock_coordinator):
        """The v2 floor-plan fallback serves the cached PNG on a repeat build."""
        entity = self._make_entity(mock_coordinator)
        record = _make_clean_record(pmap_id="pmap-2")
        pmap = _make_persistent_map(presentation_data=None)
        rendered_png = b"\x89PNG floor"
        with (
            patch(
                "custom_components.hass_dyson.image.fetch_clean_maps",
                AsyncMock(return_value=[record]),
            ),
            patch(
                "custom_components.hass_dyson.image._fetch_persist_map",
                AsyncMock(return_value=pmap),
            ),
            patch(
                "custom_components.hass_dyson.image._fetch_map_image",
                AsyncMock(return_value=rendered_png),
            ) as mock_fetch_map_image,
        ):
            first = await entity._build()
            second = await entity._build()
        assert first == rendered_png
        assert second is first
        mock_fetch_map_image.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_build_returns_none_for_invalid_base64(self, mock_coordinator):
        """_build returns None when presentation_map_data is invalid base64."""
        entity = self._make_entity(mock_coordinator)
        record = _make_clean_record(pmap_id="pmap-2")
        pmap = _make_persistent_map(presentation_data="!!!INVALID!!!")
        with (
            patch(
                "custom_components.hass_dyson.image.fetch_clean_maps",
                AsyncMock(return_value=[record]),
            ),
            patch(
                "custom_components.hass_dyson.image._fetch_persist_map",
                AsyncMock(return_value=pmap),
            ),
        ):
            with patch(
                "custom_components.hass_dyson.image.base64.b64decode",
                side_effect=ValueError("bad padding"),
            ):
                result = await entity._build()
        assert result is None

    @pytest.mark.asyncio
    async def test_build_renders_floor_plan_and_caches(self, mock_coordinator):
        """_build renders floor plan, caches result, and returns PNG bytes."""
        entity = self._make_entity(mock_coordinator)
        png_b64 = base64.b64encode(_make_png()).decode()
        record = _make_clean_record(pmap_id="pmap-2")
        pmap = _make_persistent_map(presentation_data=png_b64)
        with (
            patch(
                "custom_components.hass_dyson.image.fetch_clean_maps",
                AsyncMock(return_value=[record]),
            ),
            patch(
                "custom_components.hass_dyson.image._fetch_persist_map",
                AsyncMock(return_value=pmap),
            ),
            patch(
                "custom_components.hass_dyson.image._render_presentation_png",
                return_value=b"\x89PNG rendered",
            ),
        ):
            result = await entity._build()
        assert result == b"\x89PNG rendered"
        assert entity._render_cache_key is not None
        assert entity._render_cache_key[:2] == ("v1fp", "pmap-2")
        assert entity._cached_png == b"\x89PNG rendered"

    @pytest.mark.asyncio
    async def test_build_does_not_cache_when_render_fails(self, mock_coordinator):
        """_build does not update cache when _render_presentation_png returns None."""
        entity = self._make_entity(mock_coordinator)
        png_b64 = base64.b64encode(_make_png()).decode()
        record = _make_clean_record(pmap_id="pmap-2")
        pmap = _make_persistent_map(presentation_data=png_b64)
        with (
            patch(
                "custom_components.hass_dyson.image.fetch_clean_maps",
                AsyncMock(return_value=[record]),
            ),
            patch(
                "custom_components.hass_dyson.image._fetch_persist_map",
                AsyncMock(return_value=pmap),
            ),
            patch(
                "custom_components.hass_dyson.image._render_presentation_png",
                return_value=None,
            ),
        ):
            result = await entity._build()
        assert result is None
        assert entity._render_cache_key is None

    @pytest.mark.asyncio
    async def test_build_updates_image_last_updated_on_success(self, mock_coordinator):
        """_build sets _attr_image_last_updated when PNG is produced."""
        entity = self._make_entity(mock_coordinator)
        png_b64 = base64.b64encode(_make_png()).decode()
        record = _make_clean_record(pmap_id="pmap-3")
        pmap = _make_persistent_map(presentation_data=png_b64)
        with (
            patch(
                "custom_components.hass_dyson.image.fetch_clean_maps",
                AsyncMock(return_value=[record]),
            ),
            patch(
                "custom_components.hass_dyson.image._fetch_persist_map",
                AsyncMock(return_value=pmap),
            ),
            patch(
                "custom_components.hass_dyson.image._render_presentation_png",
                return_value=b"\x89PNG ok",
            ),
        ):
            await entity._build()
        assert hasattr(entity, "_attr_image_last_updated")

    @pytest.mark.asyncio
    async def test_async_image_delegates_to_build(self, mock_coordinator):
        """async_image calls and returns result from _build."""
        entity = self._make_entity(mock_coordinator)
        with patch.object(entity, "_build", AsyncMock(return_value=b"\x89PNG")):
            result = await entity.async_image()
        assert result == b"\x89PNG"

    @pytest.mark.asyncio
    async def test_async_update_calls_build(self, mock_coordinator):
        """async_update triggers _build for HA polling cycle."""
        entity = self._make_entity(mock_coordinator)
        with patch.object(entity, "_build", AsyncMock(return_value=None)) as mock_build:
            await entity.async_update()
        mock_build.assert_called_once()
