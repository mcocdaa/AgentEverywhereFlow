"""Target discovery, hit-testing, CDP discovery, thumbnail, and move routes."""

from __future__ import annotations

import io
from typing import Any

from fastapi import APIRouter, HTTPException, Query, status
from fastapi.responses import Response
from PIL import Image

from agenteverywhereflow.capturer.base import TargetInfo, TargetType
from agenteverywhereflow.capturer.selector import resolve_display, resolve_target
from agenteverywhereflow.server.runtime import (
    ServerContext,
    parse_region_target_id,
    serialize_target,
)
from agenteverywhereflow.server.schemas import (
    CdpTargetsResponse,
    MoveTargetRequest,
    MoveTargetResponse,
    TargetAtPointResponse,
    TargetModel,
)


def create_targets_router(ctx: ServerContext) -> APIRouter:
    """Create routes under ``/api/v1/targets``."""
    router = APIRouter()

    @router.get("/api/v1/targets", response_model=list[TargetModel])
    def list_targets(
        displays_only: bool = False,
        windows_only: bool = False,
    ) -> list[dict[str, Any]]:
        """List active screens and application windows available for binding."""
        capturer = ctx.get_capturer()
        targets = capturer.list_targets(
            include_displays=not windows_only,
            include_windows=not displays_only,
        )
        return [serialize_target(t) for t in targets]

    @router.get("/api/v1/targets/at-point", response_model=TargetAtPointResponse)
    def target_at_point(
        x: int = Query(..., description="Virtual screen X coordinate"),
        y: int = Query(..., description="Virtual screen Y coordinate"),
        exclude_pid: int | None = Query(
            default=None,
            description="Optional OS PID to ignore (e.g. desktop picker overlay PID)",
        ),
    ) -> dict[str, Any]:
        """Return the topmost target window or display under screen coordinate ``(x, y)``."""
        capturer = ctx.get_capturer()
        at_point_fn = getattr(capturer, "target_at_point", None)
        found: TargetInfo | None = None
        used_native = False
        if callable(at_point_fn):
            try:
                candidate = at_point_fn(x, y, exclude_pid=exclude_pid)
                if candidate is None or isinstance(candidate, TargetInfo):
                    found = candidate
                    used_native = True
            except TypeError:
                try:
                    candidate = at_point_fn(x, y)
                    if candidate is None or isinstance(candidate, TargetInfo):
                        found = candidate
                        used_native = True
                except Exception:
                    used_native = False
            except Exception:
                used_native = False

        if not used_native:
            all_targets = capturer.list_targets(include_displays=True, include_windows=True)
            windows = [
                t
                for t in all_targets
                if t.target_type == TargetType.WINDOW
                and not t.is_minimized
                and (exclude_pid is None or getattr(t, "pid", None) != exclude_pid)
            ]
            for t in windows:
                r = t.rect
                if r.x <= x < r.x + r.width and r.y <= y < r.y + r.height:
                    found = t
                    break
            if found is None:
                for d in all_targets:
                    if d.target_type == TargetType.DISPLAY:
                        r = d.rect
                        if r.x <= x < r.x + r.width and r.y <= y < r.y + r.height:
                            found = d
                            break
        elif found is None:
            try:
                display_candidates = capturer.list_targets(
                    include_displays=True, include_windows=False
                )
            except Exception:
                display_candidates = []
            for d in display_candidates:
                if getattr(d, "target_type", None) != TargetType.DISPLAY:
                    continue
                r = d.rect
                if r.x <= x < r.x + r.width and r.y <= y < r.y + r.height:
                    found = d
                    break

        return {"target": serialize_target(found) if found is not None else None}

    @router.get("/api/v1/targets/cdp", response_model=CdpTargetsResponse)
    def list_cdp_targets(
        endpoint: str = Query(
            default="http://127.0.0.1:9222",
            description="Chrome/Edge/Electron remote debugging HTTP endpoint",
        ),
    ) -> dict[str, Any]:
        """Discover headless Chrome DevTools Protocol page targets."""
        targets = ctx.discover_cdp_targets(endpoint=endpoint)
        return {"endpoint": endpoint, "targets": [t.model_dump() for t in targets]}

    @router.get("/api/v1/targets/{target_id}/thumbnail")
    def get_target_thumbnail(
        target_id: str,
        width: int = Query(default=360, ge=32, le=1920),
        quality: int = Query(default=70, ge=10, le=95),
    ) -> Response:
        """Capture and return a resized JPEG thumbnail for a target with 500ms TTL caching."""
        cache_key = (target_id, width, quality)
        cached = ctx.thumbnail_cache.get(cache_key)
        if cached is not None:
            return Response(
                content=cached,
                media_type="image/jpeg",
                headers={"Cache-Control": "no-cache", "X-Thumbnail-Cache": "hit"},
            )

        capturer = ctx.get_capturer()
        selected: TargetInfo | None = None
        if target_id.lower().startswith("region:"):
            selected = parse_region_target_id(target_id)
            if selected is None:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"Invalid region target_id '{target_id}'. Expected 'region:x,y,w,h'.",
                )
        else:
            selected = resolve_target(capturer.list_targets(), target_id)
            if selected is None:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail=f"No target matching '{target_id}' found.",
                )

        try:
            jpeg_bytes: bytes | None = None
            thumb_fn = getattr(capturer, "capture_thumbnail", None)
            if callable(thumb_fn):
                try:
                    raw = thumb_fn(selected, max_width=width, quality=quality)
                    if isinstance(raw, (bytes, bytearray)):
                        jpeg_bytes = bytes(raw)
                except Exception:
                    jpeg_bytes = None

            if jpeg_bytes is None:
                img = capturer.capture(selected)
                if img.width > width and img.width > 0:
                    new_height = max(1, int(img.height * (width / img.width)))
                    img = img.resize((width, new_height), Image.Resampling.LANCZOS)
                if img.mode in ("RGBA", "LA", "P"):
                    img = img.convert("RGB")
                buf = io.BytesIO()
                img.save(buf, format="JPEG", quality=quality)
                jpeg_bytes = buf.getvalue()
        except HTTPException:
            raise
        except Exception as exc:
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=f"Failed to capture thumbnail for '{target_id}': {exc}",
            ) from exc

        ctx.thumbnail_cache.set(cache_key, jpeg_bytes)
        return Response(
            content=jpeg_bytes,
            media_type="image/jpeg",
            headers={"Cache-Control": "no-cache", "X-Thumbnail-Cache": "miss"},
        )

    @router.post("/api/v1/targets/{target_id}/move", response_model=MoveTargetResponse)
    def move_target(target_id: str, req: MoveTargetRequest) -> dict[str, Any]:
        """Move a window target to the specified display (e.g. virtual display)."""
        capturer = ctx.get_capturer()
        all_targets = capturer.list_targets()
        selected = resolve_target(all_targets, target_id)
        if not selected:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"No window matching query '{target_id}' found.",
            )
        if selected.target_type != TargetType.WINDOW:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Only window targets can be relocated to another display.",
            )
        disp = resolve_display(all_targets, req.display_id)
        if not disp:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"No display matching '{req.display_id}' found.",
            )
        if not capturer.move_window_to_display(selected, disp):
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=f"Failed to relocate window '{selected.title}' to {disp.title}.",
            )
        return {
            "success": True,
            "target": {
                "target_id": selected.target_id,
                "title": selected.title,
                "rect": {
                    "x": selected.rect.x,
                    "y": selected.rect.y,
                    "width": selected.rect.width,
                    "height": selected.rect.height,
                },
            },
            "display": {
                "target_id": disp.target_id,
                "title": disp.title,
                "rect": {
                    "x": disp.rect.x,
                    "y": disp.rect.y,
                    "width": disp.rect.width,
                    "height": disp.rect.height,
                },
            },
        }

    return router
