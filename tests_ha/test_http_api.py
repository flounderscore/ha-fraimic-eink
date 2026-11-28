"""Home Assistant HTTP authorization and library original responses."""

from __future__ import annotations

import io
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from aiohttp import FormData
from homeassistant.components.http.auth import async_sign_path
from homeassistant.core import HomeAssistant
from PIL import Image

from custom_components.fraimic.library import get_library


@pytest.mark.usefixtures("loaded_entry")
async def test_panel_posts_and_deletes_require_admin(
    hass_client: Any, hass_read_only_access_token: str
) -> None:
    client = await hass_client(hass_read_only_access_token)
    for method, path in (
        ("POST", "library/upload"),
        ("POST", "library/image/art"),
        ("DELETE", "library/image/art"),
        ("POST", "library/image/art/crop"),
        ("POST", "library/image/art/preview"),
        ("POST", "library/album"),
        ("POST", "library/send"),
        ("POST", "scenes"),
        ("POST", "scenes/scene"),
        ("DELETE", "scenes/scene"),
        ("POST", "scenes/scene/send"),
        ("POST", "packs/pack/install"),
        ("POST", "packs/pack/uninstall"),
        ("POST", "player/control"),
        ("POST", "player/queue"),
    ):
        response = await client.request(method, f"/api/fraimic/{path}")
        assert response.status == 403, (method, path)

    response = await client.get("/api/fraimic/library")
    assert response.status == 200


@pytest.mark.usefixtures("loaded_entry")
async def test_library_original_type_comes_from_image_bytes(
    hass: HomeAssistant,
    hass_client: Any,
    hass_client_no_auth: Any,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    library = get_library(hass)
    assert library is not None
    monkeypatch.setattr(library, "originals_dir", tmp_path)
    monkeypatch.setattr(library, "manifest_path", tmp_path / "manifest.json")
    monkeypatch.setattr(library, "schedule_backfill", lambda _image_id: None)

    buffer = io.BytesIO()
    Image.new("RGB", (12, 16), "teal").save(buffer, "PNG")
    raw = buffer.getvalue()
    form = FormData()
    form.add_field("file", raw, filename="picture.jpg", content_type="image/jpeg")
    admin = await hass_client()
    uploaded = await admin.post("/api/fraimic/library/upload", data=form)
    assert uploaded.status == 200
    image = await uploaded.json()
    assert image["content_type"] == "image/png"
    image_id = image["image_id"]

    # Simulate filename-derived metadata from a library created by an older release.
    library.get(image_id).content_type = "text/html"
    path = f"/api/fraimic/library/image/{image_id}"
    signed = async_sign_path(hass, path, timedelta(minutes=1), use_content_user=True)
    client = await hass_client_no_auth()
    original = await client.get(signed)
    assert original.status == 200
    assert original.content_type == "image/png"
    assert original.headers["X-Content-Type-Options"] == "nosniff"
    assert await original.read() == raw

    deleted = await admin.delete(path)
    assert deleted.status == 200
