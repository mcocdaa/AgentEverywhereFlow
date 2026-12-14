"""Tests for coordinate projection and explicit CoordinateMode semantics."""

import pytest

from agenteverywhereflow.actions.coords import CoordinateMode, CoordinateProjector
from agenteverywhereflow.capturer.base import Rect, TargetInfo, TargetType


def test_coordinate_projector_display() -> None:
    target = TargetInfo(
        target_id="display:1",
        target_type=TargetType.DISPLAY,
        title="Primary Display",
        rect=Rect(x=0, y=0, width=1920, height=1080),
    )

    sx, sy = CoordinateProjector.to_screen_coords(
        target=target, x=500, y=400, img_width=1920, img_height=1080
    )
    assert sx == 500
    assert sy == 400


def test_coordinate_projector_offset_window() -> None:
    target = TargetInfo(
        target_id="hwnd:123",
        target_type=TargetType.WINDOW,
        title="App Window",
        rect=Rect(x=200, y=100, width=800, height=600),
    )

    sx, sy = CoordinateProjector.to_screen_coords(
        target=target, x=150, y=50, img_width=800, img_height=600
    )
    assert sx == 350
    assert sy == 150


def test_coordinate_projector_one_one_not_misscaled_in_pixel_mode() -> None:
    """Pixel (1, 1) in PIXEL mode must map to offset + (1, 1), never bottom-right corner."""
    target = TargetInfo(
        target_id="hwnd:123",
        target_type=TargetType.WINDOW,
        title="App Window",
        rect=Rect(x=100, y=200, width=800, height=600),
    )

    sx, sy = CoordinateProjector.to_screen_coords(
        target=target, x=1, y=1, img_width=800, img_height=600, mode=CoordinateMode.PIXEL
    )
    assert (sx, sy) == (101, 201)

    # Default mode is PIXEL — (1, 1) must still map to (101, 201)
    sx_default, sy_default = CoordinateProjector.to_screen_coords(
        target=target, x=1, y=1, img_width=800, img_height=600
    )
    assert (sx_default, sy_default) == (101, 201)


def test_coordinate_projector_ratio_and_legacy_is_normalized() -> None:
    target = TargetInfo(
        target_id="hwnd:123",
        target_type=TargetType.WINDOW,
        title="App Window",
        rect=Rect(x=100, y=100, width=1000, height=500),
    )

    sx, sy = CoordinateProjector.to_screen_coords(
        target=target, x=0.5, y=0.5, img_width=1000, img_height=500, mode=CoordinateMode.RATIO
    )
    assert (sx, sy) == (600, 350)

    # (1.0, 1.0) in RATIO mode maps to clamped bottom-right pixel
    sx_br, sy_br = CoordinateProjector.to_screen_coords(
        target=target, x=1.0, y=1.0, img_width=1000, img_height=500, mode=CoordinateMode.RATIO
    )
    assert (sx_br, sy_br) == (1099, 599)

    # Legacy is_normalized=True maps to RATIO mode
    sx_leg, sy_leg = CoordinateProjector.to_screen_coords(
        target=target, x=0.5, y=0.5, img_width=1000, img_height=500, is_normalized=True
    )
    assert (sx_leg, sy_leg) == (600, 350)


def test_coordinate_projector_normalized_1000() -> None:
    target = TargetInfo(
        target_id="display:1",
        target_type=TargetType.DISPLAY,
        title="Wide Display",
        rect=Rect(x=100, y=50, width=2000, height=1000),
    )

    # Center (500, 500) -> (100 + 1000, 50 + 500)
    assert CoordinateProjector.to_screen_coords(
        target=target,
        x=500,
        y=500,
        img_width=1920,
        img_height=1080,
        mode=CoordinateMode.NORMALIZED_1000,
    ) == (1100, 550)

    # (1, 1) in NORMALIZED_1000 -> (100 + 2, 50 + 1)
    assert CoordinateProjector.to_screen_coords(
        target=target,
        x=1,
        y=1,
        img_width=1920,
        img_height=1080,
        mode=CoordinateMode.NORMALIZED_1000,
    ) == (102, 51)


def test_coordinate_projector_retina_and_zero_image_guard() -> None:
    target = TargetInfo(
        target_id="display:1",
        target_type=TargetType.DISPLAY,
        title="Retina Display",
        rect=Rect(x=0, y=0, width=1440, height=900),
    )

    assert CoordinateProjector.to_screen_coords(
        target=target, x=1440, y=900, img_width=2880, img_height=1800, mode=CoordinateMode.PIXEL
    ) == (720, 450)

    # Zero image dimensions must not raise ZeroDivisionError
    sx, sy = CoordinateProjector.to_screen_coords(
        target=target, x=10, y=10, img_width=0, img_height=0, mode=CoordinateMode.PIXEL
    )
    assert 0 <= sx < 1440
    assert 0 <= sy < 900

    with pytest.raises(ValueError, match="Unsupported coordinate mode"):
        CoordinateProjector.to_screen_coords(
            target=target,
            x=10,
            y=10,
            img_width=100,
            img_height=100,
            mode="invalid",  # type: ignore[arg-type]
        )
