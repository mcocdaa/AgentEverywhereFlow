"""Coordinate mapping and transformation between target viewports and physical screen."""

from __future__ import annotations

from enum import StrEnum

from agenteverywhereflow.capturer.base import TargetInfo


class CoordinateMode(StrEnum):
    """Explicit coordinate space used to project viewport coordinates onto screen space.

    - ``PIXEL``: Image pixel coordinates in ``[0, img_width] x [0, img_height]`` (default).
    - ``RATIO``: Normalized ratios in ``[0.0, 1.0] x [0.0, 1.0]``.
    - ``NORMALIZED_1000``: Normalized milli-units in ``[0, 1000] x [0, 1000]``.
    """

    PIXEL = "pixel"
    RATIO = "ratio"
    NORMALIZED_1000 = "normalized_1000"


class CoordinateProjector:
    """Projects viewport/image coordinates onto physical screen coordinates."""

    @staticmethod
    def to_screen_coords(
        target: TargetInfo,
        x: float,
        y: float,
        img_width: int,
        img_height: int,
        mode: CoordinateMode = CoordinateMode.PIXEL,
        is_normalized: bool = False,
    ) -> tuple[int, int]:
        """Convert image/viewport coordinates into global desktop coordinates.

        Args:
            target: The TargetInfo representing the active screen or window.
            x: Horizontal coordinate in the coordinate space declared by ``mode``.
            y: Vertical coordinate in the coordinate space declared by ``mode``.
            img_width: Width of the image analyzed by the VLM (used in ``PIXEL`` mode).
            img_height: Height of the image analyzed by the VLM (used in ``PIXEL`` mode).
            mode: Explicit coordinate space (defaults to ``CoordinateMode.PIXEL``).
            is_normalized: Legacy shorthand equivalent to ``mode=CoordinateMode.RATIO``.

        Returns:
            ``(screen_x, screen_y)`` clamped inside ``target.rect`` for OS-level mouse input.
        """
        effective_mode = (
            CoordinateMode.RATIO if (is_normalized and mode == CoordinateMode.PIXEL) else mode
        )

        if effective_mode == CoordinateMode.RATIO:
            rel_x = x * target.rect.width
            rel_y = y * target.rect.height
        elif effective_mode == CoordinateMode.NORMALIZED_1000:
            rel_x = (x / 1000.0) * target.rect.width
            rel_y = (y / 1000.0) * target.rect.height
        elif effective_mode == CoordinateMode.PIXEL:
            scale_x = target.rect.width / max(1, img_width)
            scale_y = target.rect.height / max(1, img_height)
            rel_x = x * scale_x
            rel_y = y * scale_y
        else:
            raise ValueError(f"Unsupported coordinate mode: {effective_mode!r}")

        max_x = max(0, target.rect.width - 1)
        max_y = max(0, target.rect.height - 1)
        rel_x = max(0.0, min(rel_x, float(max_x)))
        rel_y = max(0.0, min(rel_y, float(max_y)))

        screen_x = int(target.rect.x + rel_x)
        screen_y = int(target.rect.y + rel_y)

        return screen_x, screen_y
