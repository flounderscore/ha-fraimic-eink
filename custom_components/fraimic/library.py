"""Shared media library for Fraimic frames.

Stores uploaded originals once under ``<config>/fraimic_library/`` and caches
rendered ``.bin``/preview pairs per (resolution + conversion params), so
playlists, scenes, and repeat sends never pay the (seconds-long, CPU-bound)
OKLab dither cost twice for the same result.

Layout on disk:

    fraimic_library/
      manifest.json                     image metadata (albums, crops, ...)
      originals/{image_id}_{filename}   uploaded source, byte-exact
      thumbs/{image_id}.jpg             panel grid thumbnail (derived, on demand)
      renders/{image_id}/{WxH}_{hash}.bin/.png/.json   cached conversions

Only originals + manifest are canonical; everything else is a derivative that
can be regenerated (and is, by the background backfill worker).
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import shutil
import time
import uuid
from collections.abc import Awaitable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Generic, TypeVar

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError

from .api import FraimicError, FraimicTimeoutError
from .const import (
    ATTR_FIT,
    ATTR_ROTATE,
    CONF_DELIVERY_MODE,
    DELIVERY_HYBRID,
    DOMAIN,
    LIBRARY_ALBUM_DEFAULT,
    LIBRARY_DIR,
    LIBRARY_THUMB_SIZE,
    MAX_SOURCE_BYTES,
    MAX_SOURCE_PIXELS,
    PLAYLIST_TONE_VALUES,
)
from .delivery import async_use_cloud
from .helpers import loaded_fraimic_entries, resolve_render_params
from .image_convert import bin_to_png, convert_image, is_valid_bin
from .library_model import (
    Creation,
    LibraryImage,
    all_albums,
    manifest_from_dict,
    manifest_to_dict,
    normalize_crop,
    render_cache_key,
    resolution_key,
    safe_filename,
)
from .power import DEFER_REASONS, SKIP_DUPLICATE, TRIGGER_MANUAL

_LOGGER = logging.getLogger(__name__)

_ADHOC_PREVIEW_OVERRIDES = {
    "fit",
    "mode",
    "saturation",
    "contrast",
    "sharpen",
    "tone",
}

DATA_LIBRARY = "library"
_T = TypeVar("_T")


@dataclass(frozen=True)
class _AsyncOutcome(Generic[_T]):
    result: _T | None
    error: BaseException | None
    cancelled: bool


async def _async_await_cancellation_safe(
    awaitable: Awaitable[_T],
) -> _AsyncOutcome[_T]:
    """Settle an awaitable before propagating cancellation to its caller."""
    task = asyncio.ensure_future(awaitable)
    cancelled = False
    while not task.done():
        try:
            await asyncio.shield(task)
        except asyncio.CancelledError:
            cancelled = True
        except Exception:
            break
    try:
        result = task.result()
    except (Exception, asyncio.CancelledError) as err:
        return _AsyncOutcome(None, err, cancelled)
    return _AsyncOutcome(result, None, cancelled)


@callback
def get_library(hass: HomeAssistant) -> FraimicLibrary | None:
    """Return the domain-wide library manager, if initialized."""
    return hass.data.get(DOMAIN, {}).get(DATA_LIBRARY)


async def async_delete_library_image(hass: HomeAssistant, image_id: str) -> None:
    """Delete an original and prune every persisted reference to it."""
    library = get_library(hass)
    if library is None:
        raise HomeAssistantError("Fraimic is not set up")

    # Local imports avoid loading the playlist/scene graph from this core
    # storage module until referential cleanup is actually needed.
    from .playlists import DATA_PLAYLISTS, PlaylistManager
    from .scenes import get_scene_manager

    entries = loaded_fraimic_entries(hass)
    if scenes := get_scene_manager(hass):
        await scenes.async_prune_image(image_id)
    playlists = hass.data.get(DOMAIN, {}).get(DATA_PLAYLISTS)
    affected: set[str] = set()
    if isinstance(playlists, PlaylistManager):
        affected = await playlists.async_prune_image(image_id)
    for entry in entries:
        scheduler = entry.runtime_data.scheduler
        await scheduler.async_prune_library_image(image_id)
        if (
            isinstance(playlists, PlaylistManager)
            and playlists.assignments.get(entry.entry_id) in affected
        ):
            await scheduler.async_refresh_playlist()
    await library.async_delete_image(image_id)


class FraimicLibrary:
    """Domain-level image library shared by every configured frame."""

    def __init__(self, hass: HomeAssistant) -> None:
        self.hass = hass
        self.root = Path(hass.config.path(LIBRARY_DIR))
        self.originals_dir = self.root / "originals"
        self.thumbs_dir = self.root / "thumbs"
        self.renders_dir = self.root / "renders"
        self.manifest_path = self.root / "manifest.json"
        self.images: dict[str, LibraryImage] = {}
        self._manifest_lock = asyncio.Lock()
        self._backfill_queue: asyncio.Queue[str] = asyncio.Queue()
        self._backfill_pending: set[str] = set()
        self._backfill_task: asyncio.Task | None = None
        # Serializes account-gallery imports so two runs can't both add an item.
        self.import_lock = asyncio.Lock()

    # ------------------------------------------------------------- lifecycle

    async def async_setup(self) -> None:
        """Create directories, load the manifest, start the backfill worker."""
        self.images = await self.hass.async_add_executor_job(self._setup_sync)
        self._backfill_task = self.hass.async_create_background_task(
            self._async_backfill_worker(), name="fraimic_library_backfill"
        )

    def _setup_sync(self) -> dict[str, LibraryImage]:
        for path in (self.root, self.originals_dir, self.thumbs_dir, self.renders_dir):
            path.mkdir(parents=True, exist_ok=True)
        if not self.manifest_path.exists():
            return {}
        try:
            data = json.loads(self.manifest_path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as err:
            # Never wipe a manifest we failed to parse — move it aside so the
            # originals stay recoverable, and start empty.
            _LOGGER.error(
                "Fraimic library manifest is unreadable (%s); starting fresh", err
            )
            try:
                self.manifest_path.rename(self.manifest_path.with_suffix(".corrupt"))
            except OSError:
                pass
            return {}
        return manifest_from_dict(data)

    async def async_shutdown(self) -> None:
        if self._backfill_task is not None:
            self._backfill_task.cancel()
            self._backfill_task = None

    async def _async_save_manifest(self) -> None:
        async with self._manifest_lock:
            data = manifest_to_dict(self.images)
            await self.hass.async_add_executor_job(self._write_manifest_sync, data)

    def _write_manifest_sync(self, data: dict[str, Any]) -> None:
        tmp = self.manifest_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=2, sort_keys=True), encoding="utf-8")
        tmp.replace(self.manifest_path)

    # ------------------------------------------------------------------ CRUD

    def get(self, image_id: str) -> LibraryImage:
        image = self.images.get(image_id)
        if image is None:
            raise HomeAssistantError(f"No library image with id {image_id}")
        return image

    def original_path(self, image: LibraryImage) -> Path:
        return self.originals_dir / f"{image.image_id}_{safe_filename(image.filename)}"

    async def async_add_image(
        self,
        data: bytes,
        filename: str,
        *,
        albums: list[str] | None = None,
        source_url: str | None = None,
        license_text: str | None = None,
        attribution: str | None = None,
        creation: Creation | None = None,
    ) -> LibraryImage:
        """Store an uploaded original and register it in the manifest."""
        if len(data) > MAX_SOURCE_BYTES:
            raise HomeAssistantError("Image is too large for the library")
        image_id = uuid.uuid4().hex[:12]
        filename = safe_filename(filename)

        def _store() -> LibraryImage:
            width, height, content_type = _probe_image(data)
            if width * height > MAX_SOURCE_PIXELS:
                raise ValueError(f"image is too large ({width}x{height})")
            image = LibraryImage(
                image_id=image_id,
                filename=filename,
                content_type=content_type,
                uploaded_at=time.time(),
                width=width,
                height=height,
                albums=[a for a in (albums or []) if a.strip()] or [LIBRARY_ALBUM_DEFAULT],
                source_url=source_url,
                license=license_text,
                attribution=attribution,
                creation=creation,
            )
            self.original_path(image).write_bytes(data)
            return image

        try:
            image = await self.hass.async_add_executor_job(_store)
        except ValueError as err:
            raise HomeAssistantError(f"Not a supported image: {err}") from err

        self.images[image_id] = image
        await self._async_save_manifest()
        self.schedule_backfill(image_id)
        return image

    async def async_delete_image(self, image_id: str) -> None:
        image = self.get(image_id)
        self.images.pop(image_id, None)
        self._backfill_pending.discard(image_id)
        await self._async_save_manifest()

        def _remove() -> None:
            self.original_path(image).unlink(missing_ok=True)
            (self.thumbs_dir / f"{image_id}.jpg").unlink(missing_ok=True)
            shutil.rmtree(self.renders_dir / image_id, ignore_errors=True)

        await self.hass.async_add_executor_job(_remove)

    async def async_update_image(
        self,
        image_id: str,
        *,
        albums: list[str] | None = None,
    ) -> LibraryImage:
        image = self.get(image_id)
        if albums is not None:
            image.albums = [a for a in albums if a.strip()] or [LIBRARY_ALBUM_DEFAULT]
        await self._async_save_manifest()
        return image

    async def async_rename_image(self, image_id: str, filename: str) -> LibraryImage:
        """Rename an original while preserving its stable library id."""
        image = self.get(image_id)
        filename = safe_filename(filename)
        if filename == image.filename:
            return image

        old_filename = image.filename
        old_path = self.original_path(image)
        new_path = self.originals_dir / f"{image.image_id}_{filename}"

        staged = await _async_await_cancellation_safe(
            self.hass.async_add_executor_job(shutil.copyfile, old_path, new_path)
        )
        if isinstance(staged.error, OSError):
            err = staged.error
            raise HomeAssistantError(f"Could not rename image: {err}") from err
        if staged.error is not None:
            raise staged.error
        cancelled = staged.cancelled

        image.filename = filename

        async def _rollback(save_error: BaseException) -> bool:
            rollback = await _async_await_cancellation_safe(
                self.hass.async_add_executor_job(new_path.unlink)
            )
            image.filename = old_filename
            if isinstance(rollback.error, OSError):
                rollback_err = rollback.error
                raise HomeAssistantError(
                    f"Image rename manifest save failed ({save_error}); "
                    f"the staged copy could not be removed ({rollback_err})"
                ) from rollback_err
            if rollback.error is not None:
                raise rollback.error
            return rollback.cancelled

        save_task = self.hass.async_create_task(self._async_save_manifest())
        # Executor-backed manifest writes keep running after their waiter is
        # cancelled. Wait until the commit boundary is known before choosing
        # whether the filesystem rename must be rolled back.
        save = await _async_await_cancellation_safe(save_task)
        cancelled |= save.cancelled
        if save.error is not None:
            cancelled |= await _rollback(save.error)
            if cancelled or isinstance(save.error, asyncio.CancelledError):
                raise asyncio.CancelledError from save.error
            if isinstance(save.error, OSError):
                raise HomeAssistantError(
                    f"Could not save image rename: {save.error}"
                ) from save.error
            raise save.error

        cleanup = await _async_await_cancellation_safe(
            self.hass.async_add_executor_job(old_path.unlink)
        )
        cancelled |= cleanup.cancelled
        if cleanup.error is not None:
            _LOGGER.warning(
                "Could not remove old path after renaming library image %s: %s",
                image_id,
                cleanup.error,
            )
        if cancelled:
            raise asyncio.CancelledError
        return image

    async def async_set_crop(
        self,
        image_id: str,
        width: int,
        height: int,
        box: list[float] | None,
        rotate: int | None = None,
    ) -> LibraryImage:
        """Set (or clear, with ``box=None``) the crop for one resolution.

        ``rotate`` (clockwise 90/180/270; 0 clears, None leaves untouched)
        stores the manual rotation applied alongside the crop. Every cached
        render at that resolution is stale afterwards, so they are deleted in
        the same step — a prefix match on the cache-file stem.
        """
        image = self.get(image_id)
        key = resolution_key(width, height)
        if box is None:
            image.crops.pop(key, None)
        else:
            image.crops[key] = list(normalize_crop(box))
        if rotate is not None:
            if rotate in (90, 180, 270):
                image.rotations[key] = rotate
            elif rotate == 0:
                image.rotations.pop(key, None)
            else:
                raise ValueError(f"rotate must be 0, 90, 180 or 270, got {rotate!r}")
        await self._async_save_manifest()
        await self.hass.async_add_executor_job(
            self._invalidate_renders_sync, image_id, width, height
        )
        from .render.display import discard_prepared_thumbnails

        for entry in loaded_fraimic_entries(self.hass):
            try:
                params = resolve_render_params(entry)
            except HomeAssistantError as err:
                _LOGGER.debug(
                    "Skipping thumbnail invalidation for %s: %s", entry.entry_id, err
                )
                continue
            if _crop_key_size(params) != (width, height):
                continue
            discard_prepared_thumbnails(
                self.hass, entry_id=entry.entry_id, image_id=image_id
            )
            scheduler = entry.runtime_data.scheduler
            if any(
                (screen.source or {}).get("library_image") == image_id
                for screen in (*scheduler.screens, *scheduler.queued_slides)
            ):
                scheduler.invalidate_preprocessing()
        self.schedule_backfill(image_id)
        return image

    def _invalidate_renders_sync(self, image_id: str, width: int, height: int) -> None:
        # Crop keys are wall-visible dims but cache stems are native frame
        # dims, so a frame mounted at 90°/270° stores under the transposed
        # stem — invalidate both orientations.
        render_dir = self.renders_dir / image_id
        if not render_dir.is_dir():
            return
        prefixes = (
            f"{resolution_key(width, height)}_",
            f"{resolution_key(height, width)}_",
        )
        for path in render_dir.iterdir():
            if path.name.startswith(prefixes):
                path.unlink(missing_ok=True)

    # ---------------------------------------------------------------- albums

    def albums(self) -> list[str]:
        return all_albums(self.images)

    async def async_rename_album(self, old: str, new: str) -> None:
        if old == LIBRARY_ALBUM_DEFAULT:
            raise HomeAssistantError(
                f"The {LIBRARY_ALBUM_DEFAULT!r} album cannot be renamed"
            )
        new = new.strip()
        if not new:
            raise HomeAssistantError("Album name cannot be empty")
        for image in self.images.values():
            image.albums = [
                new if album == old else album for album in image.normalized_albums()
            ]
        await self._async_save_manifest()

    async def async_delete_album(self, name: str) -> None:
        if name == LIBRARY_ALBUM_DEFAULT:
            raise HomeAssistantError(
                f"The {LIBRARY_ALBUM_DEFAULT!r} album cannot be deleted"
            )
        for image in self.images.values():
            image.albums = [a for a in image.normalized_albums() if a != name] or [
                LIBRARY_ALBUM_DEFAULT
            ]
        await self._async_save_manifest()

    # ------------------------------------------------------------- retrieval

    async def async_get_original(self, image_id: str) -> tuple[bytes, str]:
        path = self.original_path(self.get(image_id))

        def _read() -> tuple[bytes, str]:
            data = path.read_bytes()
            # Older manifests contain filename-derived types. Inspect the bytes
            # we actually send, including for originals added by older versions.
            _, _, content_type = _probe_image(data)
            return data, content_type

        try:
            return await self.hass.async_add_executor_job(_read)
        except OSError as err:
            raise HomeAssistantError(
                f"Library file for {image_id} is missing: {err}"
            ) from err
        except ValueError as err:
            raise HomeAssistantError(
                f"Could not read library image {image_id}: {err}"
            ) from err

    async def async_get_thumbnail(self, image_id: str) -> bytes:
        image = self.get(image_id)
        thumb_path = self.thumbs_dir / f"{image_id}.jpg"

        def _thumb() -> bytes:
            if thumb_path.exists():
                return thumb_path.read_bytes()
            data = _make_thumbnail(self.original_path(image))
            thumb_path.write_bytes(data)
            return data

        try:
            return await self.hass.async_add_executor_job(_thumb)
        except (OSError, ValueError) as err:
            raise HomeAssistantError(f"Could not thumbnail {image_id}: {err}") from err

    # ------------------------------------------------------------- rendering

    async def async_render_for_entry(
        self,
        image_id: str,
        entry: ConfigEntry,
        overrides: dict | None = None,
        *,
        persist: bool = True,
    ) -> tuple[bytes, bytes | None, str]:
        """Render for one frame; drafts may reuse cache hits without writing new ones."""
        image = self.get(image_id)
        params = resolve_render_params(entry, overrides)
        crop_width, crop_height = _crop_key_size(params)
        # A per-call rotate override changes the wall aspect, so the saved
        # crop/rotation pair (drawn for the mount orientation) no longer fits.
        if overrides and overrides.get("crop") is not None:
            crop = normalize_crop(overrides["crop"])
        elif overrides and (
            overrides.get(ATTR_ROTATE)
            or overrides.get(ATTR_FIT) in {"contain", "contain_black", "stretch"}
        ):
            crop = None
        else:
            crop = image.crop_for(crop_width, crop_height)
        if not (overrides and overrides.get(ATTR_ROTATE)) and (
            saved_rotate := image.rotation_for(crop_width, crop_height)
        ):
            # Crop first (original space), then rotate — matching the
            # pipeline order, so the pair stays consistent.
            params["rotate"] = (params["rotate"] + saved_rotate) % 360
        cache_params = dict(params)
        cache_params["crop"] = list(crop) if crop else None
        key = render_cache_key(cache_params)
        render_dir = self.renders_dir / image_id

        cached = await self.hass.async_add_executor_job(
            self._read_render_sync, render_dir, key, params["width"], params["height"]
        )
        if cached is not None:
            return cached

        try:
            source = await self.hass.async_add_executor_job(
                self.original_path(image).read_bytes
            )
        except OSError as err:
            raise HomeAssistantError(
                f"Library file for {image_id} is missing: {err}"
            ) from err
        try:
            bin_data, preview_png, used_mode = await self.hass.async_add_executor_job(
                lambda: convert_image(source, **params, crop=crop)
            )
        except Exception as err:  # noqa: BLE001 - Pillow raises a variety of errors
            raise HomeAssistantError(f"Could not convert library image: {err}") from err

        if not persist:
            return bin_data, preview_png, used_mode

        try:
            await self.hass.async_add_executor_job(
                self._write_render_sync,
                render_dir,
                key,
                bin_data,
                preview_png,
                used_mode,
            )
        except OSError as err:
            _LOGGER.warning("Could not write render cache for %s: %s", image_id, err)
        return bin_data, preview_png, used_mode

    def _read_render_sync(
        self, render_dir: Path, key: str, width: int, height: int
    ) -> tuple[bytes, bytes | None, str] | None:
        bin_path = render_dir / f"{key}.bin"
        png_path = render_dir / f"{key}.png"
        meta_path = render_dir / f"{key}.json"
        if not (bin_path.exists() and png_path.exists() and meta_path.exists()):
            return None
        try:
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
            bin_data = bin_path.read_bytes()
            if not is_valid_bin(bin_data, width, height):
                # Damaged cache file: a miss, so it is regenerated and rewritten.
                return None
            return bin_data, png_path.read_bytes(), str(meta.get("mode", "auto"))
        except (OSError, ValueError):
            return None

    def _write_render_sync(
        self,
        render_dir: Path,
        key: str,
        bin_data: bytes,
        preview_png: bytes | None,
        mode: str,
    ) -> None:
        render_dir.mkdir(parents=True, exist_ok=True)

        def _atomic_write(path: Path, write) -> None:
            tmp = path.with_name(f"{path.name}.{uuid.uuid4().hex}.tmp")
            write(tmp)
            tmp.replace(path)

        _atomic_write(
            render_dir / f"{key}.bin", lambda path: path.write_bytes(bin_data)
        )
        if preview_png is not None:
            _atomic_write(
                render_dir / f"{key}.png", lambda path: path.write_bytes(preview_png)
            )
        _atomic_write(
            render_dir / f"{key}.json",
            lambda path: path.write_text(json.dumps({"mode": mode}), encoding="utf-8"),
        )

    async def async_send_to_entry(
        self,
        image_id: str,
        entry: ConfigEntry,
        overrides: dict | None = None,
        *,
        trigger: str = TRIGGER_MANUAL,
    ) -> bool:
        """Render (cache-aware) and upload one library image to one frame."""
        image = self.get(image_id)
        runtime = entry.runtime_data
        async with runtime.upload_lock:
            rendered = await self.async_render_for_entry(image_id, entry, overrides)
            return await async_upload_rendered(
                entry,
                *rendered,
                media_title=image.filename,
                lock=False,
                queue_if_asleep=True,
                trigger=trigger,
                source={"library_image": image_id},
            )

    async def async_render_adhoc_preview(
        self,
        image_id: str,
        entry: ConfigEntry,
        box: list[float] | None,
        rotate: int | None = None,
        overrides: dict[str, Any] | None = None,
        *,
        full_resolution: bool = False,
    ) -> bytes:
        """Dithered preview PNG for an arbitrary (possibly unsaved) crop box.

        Backs the crop editor's "Preview on e-ink" button: shows exactly what
        the panel will render for the box (and manual ``rotate``) being
        edited, without saving anything, uploading anything, or polluting the
        render cache. A box/rotation pair that matches the saved state goes
        through the normal cached path.

        ``full_resolution`` decodes the final panel buffer, preserving every
        dither pixel for physical-size and 1:1 inspection.
        """
        image = self.get(image_id)
        params = resolve_render_params(entry)
        overrides = overrides or {}
        unknown = set(overrides) - _ADHOC_PREVIEW_OVERRIDES - {"tone_name"}
        if unknown:
            raise HomeAssistantError(
                f"Unsupported preview overrides: {sorted(unknown)}"
            )
        params.update(
            {
                key: value
                for key, value in overrides.items()
                if key in _ADHOC_PREVIEW_OVERRIDES
            }
        )
        if (tone_name := overrides.get("tone_name")) in PLAYLIST_TONE_VALUES:
            params["tone"] = PLAYLIST_TONE_VALUES[tone_name]
        crop = normalize_crop(box) if box is not None else None
        crop_width, crop_height = _crop_key_size(params)
        if rotate is None:
            rotate = image.rotation_for(crop_width, crop_height)
        if (
            not overrides
            and crop == image.crop_for(crop_width, crop_height)
            and rotate == image.rotation_for(crop_width, crop_height)
        ):
            packed, preview_png, _ = await self.async_render_for_entry(image_id, entry)
            if full_resolution:
                return await self.hass.async_add_executor_job(
                    bin_to_png,
                    packed,
                    params["width"],
                    params["height"],
                    params["preview_rotate"],
                )
            if preview_png is not None:
                return preview_png
        if rotate:
            params["rotate"] = (params["rotate"] + rotate) % 360
        source = await self.hass.async_add_executor_job(
            self.original_path(image).read_bytes
        )
        try:
            packed, preview_png, _ = await self.hass.async_add_executor_job(
                lambda: convert_image(source, **params, crop=crop)
            )
            if full_resolution:
                preview_png = await self.hass.async_add_executor_job(
                    bin_to_png,
                    packed,
                    params["width"],
                    params["height"],
                    params["preview_rotate"],
                )
        except Exception as err:  # noqa: BLE001 - Pillow raises a variety of errors
            raise HomeAssistantError(f"Could not render the preview: {err}") from err
        if preview_png is None:  # pragma: no cover - preview=True is the default
            raise HomeAssistantError("Renderer returned no preview")
        return preview_png

    # -------------------------------------------------------------- backfill

    @callback
    def schedule_backfill(self, image_id: str) -> None:
        """Queue background render-cache generation for one image."""
        if image_id in self._backfill_pending:
            return
        self._backfill_pending.add(image_id)
        self._backfill_queue.put_nowait(image_id)

    @callback
    def schedule_full_backfill(self) -> None:
        """Queue a sweep over the whole library (e.g. after a frame loads)."""
        for image_id in self.images:
            self.schedule_backfill(image_id)

    async def _async_backfill_worker(self) -> None:
        """Serially pre-render default variants so sends are instant later.

        Strictly an optimization: any miss here is rendered on demand at send
        time, so failures only get logged.
        """
        while True:
            image_id = await self._backfill_queue.get()
            self._backfill_pending.discard(image_id)
            if image_id not in self.images:
                continue
            for entry in loaded_fraimic_entries(self.hass):
                try:
                    await self.async_render_for_entry(image_id, entry)
                except HomeAssistantError as err:
                    _LOGGER.warning(
                        "Backfill render of %s for %s failed: %s",
                        image_id,
                        entry.title,
                        err,
                    )
                except asyncio.CancelledError:
                    raise
                except Exception as err:  # noqa: BLE001 - backfill is best-effort
                    _LOGGER.warning(
                        "Backfill render of %s for %s failed unexpectedly: %s",
                        image_id,
                        getattr(entry, "title", entry.entry_id),
                        err,
                    )


async def async_upload_rendered(
    entry: ConfigEntry,
    bin_data: bytes,
    preview_png: bytes | None,
    mode: str,
    *,
    media_title: str | None = None,
    lock: bool = True,
    queue_if_asleep: bool = False,
    trigger: str = TRIGGER_MANUAL,
    source: dict | None = None,
) -> bool:
    """Upload an already-rendered buffer to one frame and update its preview.

    Shared by direct library sends and scene activation (which pre-renders all
    frames first, then uploads concurrently). Serializes against the frame's
    upload lock so a library/scene send can't interleave with a playlist or
    manual upload on the same (easily wedged) ESP32.

    ``queue_if_asleep``: queue the buffer for the frame's next wake instead of
    failing when it is unreachable (user-initiated sends).
    ``source`` is the picture's slide source, kept with a cloud preview.
    """
    runtime = entry.runtime_data
    controller = getattr(runtime, "temporary_overlays", None)
    if controller is not None:
        from .services import async_render_and_upload

        result = await async_render_and_upload(
            controller.hass, entry, b"", rendered=(bin_data, preview_png, mode),
            title=media_title, trigger=trigger, queue_if_asleep=queue_if_asleep,
            hold_playlist=False, upload_lock_held=not lock, art_source=source,
        )
        if result.get("displayed"):
            runtime.last_art = None
            runtime.media_title = media_title
            runtime.coordinator.async_update_listeners()
        return result.get("displayed", False)
    content_hash = hashlib.sha256(bin_data).hexdigest()
    power_token = runtime.power.begin(trigger)
    sending_preview = (preview_png, media_title or "Artwork") if preview_png else None

    async def _upload() -> bool:
        runtime.sending_preview = sending_preview
        if (backend := getattr(runtime, "backend", None)) is not None:
            await backend.async_deliver(bin_data)
            return False
        if await async_use_cloud(entry):
            from .services import async_deliver_cloud

            await async_deliver_cloud(
                entry, bin_data, title=media_title or "image",
                preview_png=preview_png, source=source,
            )
            return False
        hybrid = (
            entry.options.get(CONF_DELIVERY_MODE) == DELIVERY_HYBRID
            and getattr(runtime, "cloud", None) is not None
        )
        queue = (
            getattr(runtime, "send_queue", None)
            if queue_if_asleep and not hybrid
            else None
        )
        reason = runtime.power.skip_reason(
            content_hash,
            trigger,
            power_token,
            runtime.coordinator.data,
        )
        if reason is not None:
            if hybrid and queue_if_asleep and reason in DEFER_REASONS:
                from .services import async_deliver_cloud

                await async_deliver_cloud(
                    entry, bin_data, title=media_title or "image",
                    preview_png=preview_png, source=source,
                )
            elif reason in DEFER_REASONS and queue is not None:
                await queue.async_queue_deferred(
                    bin_data,
                    preview_png,
                    mode,
                    media_title or "image",
                    content_hash,
                    trigger,
                )
            elif reason == SKIP_DUPLICATE:
                runtime.last_art = None
                runtime.media_title = media_title
                if preview_png:
                    runtime.set_displayed_preview(preview_png, mode)
                runtime.coordinator.async_update_listeners()
            return reason == SKIP_DUPLICATE
        if queue is not None:
            try:
                sent_now = await queue.async_upload_or_queue(
                    bin_data,
                    preview_png,
                    mode,
                    media_title or "image",
                    content_hash,
                    trigger,
                )
            except FraimicError as err:
                raise HomeAssistantError(
                    f"Could not upload to the frame: {err}"
                ) from err
            if not sent_now:
                # Queued: the flush updates preview/title on delivery.
                return False
        else:
            from .services import async_prepare_local_delivery

            await async_prepare_local_delivery(entry)
            try:
                await runtime.client.upload_image(bin_data)
            except FraimicTimeoutError:
                # Upload may already be rendering; never fall back to cloud.
                pass
            except FraimicError as err:
                raise HomeAssistantError(
                    f"Could not upload to the frame: {err}"
                ) from err
        runtime.last_art = None
        runtime.media_title = media_title
        if preview_png:
            runtime.set_displayed_preview(preview_png, mode)
        cloud = getattr(runtime, "cloud", None)
        if cloud is not None and getattr(cloud, "preview_png", None):
            await cloud.async_clear_preview()
        await runtime.power.async_record_upload(content_hash, trigger)
        runtime.power.schedule_sleep()
        runtime.coordinator.async_update_listeners()
        return True

    try:
        if lock:
            async with runtime.upload_lock:
                return await _upload()
        else:
            return await _upload()
    finally:
        if getattr(runtime, "sending_preview", None) is sending_preview:
            runtime.sending_preview = None
        runtime.power.finish(power_token)


def _probe_image(data: bytes) -> tuple[int, int, str]:
    """Identify an encoded image and return its display dimensions and MIME type.

    Only the header is decoded. Raises ValueError for non-images — this is the
    upload-time validation that keeps junk out of the library.
    """
    import io

    from PIL import Image

    from .image_convert import _ensure_extra_decoders

    _ensure_extra_decoders()
    try:
        with Image.open(io.BytesIO(data)) as img:
            width, height = img.size
            orientation = img.getexif().get(0x0112)
            content_type = img.get_format_mimetype()
    except (OSError, Image.DecompressionBombError) as err:
        raise ValueError("undecodable image data") from err
    # Orientations 5-8 transpose the axes; the library stores display-space
    # dimensions because that's the space crop boxes are defined in.
    if orientation in (5, 6, 7, 8):
        width, height = height, width
    if not content_type or not content_type.startswith("image/"):
        content_type = "application/octet-stream"
    return width, height, content_type


def _crop_key_size(params: dict[str, Any]) -> tuple[int, int]:
    """Return wall-visible dimensions for crop storage and lookup."""
    if params.get("rotate") in (90, 270):
        return (params["height"], params["width"])
    return (params["width"], params["height"])


def _make_thumbnail(original: Path) -> bytes:
    """Render the panel-grid JPEG thumbnail for one original."""
    import io

    from PIL import Image, ImageOps

    from .image_convert import _ensure_extra_decoders

    _ensure_extra_decoders()
    with Image.open(original) as source:
        img = ImageOps.exif_transpose(source)
        img.thumbnail((LIBRARY_THUMB_SIZE, LIBRARY_THUMB_SIZE))
        if img.mode not in ("RGB", "L"):
            img = img.convert("RGB")
        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=85)
        return buf.getvalue()
