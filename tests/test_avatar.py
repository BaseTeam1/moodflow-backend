"""Profile picture: upload (US-06) with metadata stripped, collection (US-07), removal."""
import struct
import zlib

import pytest

from app.core import images
from app.core.config import settings
from tests.conftest import API, auth_headers
from tests.test_moods import run_sql

ME = f"{API}/auth/me"


def _png_chunk(kind: bytes, data: bytes) -> bytes:
    return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))


def make_png(with_text: bool = True) -> bytes:
    """1x1 grey PNG, optionally with a tEXt chunk that must be removed."""
    ihdr = struct.pack(">IIBBBBB", 1, 1, 8, 0, 0, 0, 0)
    idat = zlib.compress(b"\x00\x80")
    chunks = [_png_chunk(b"IHDR", ihdr)]
    if with_text:
        chunks.append(_png_chunk(b"tEXt", b"Comment\x00secret place"))
    chunks += [_png_chunk(b"IDAT", idat), _png_chunk(b"IEND", b"")]
    return b"\x89PNG\r\n\x1a\n" + b"".join(chunks)


def _segment(marker: int, payload: bytes) -> bytes:
    return bytes([0xFF, marker]) + struct.pack(">H", len(payload) + 2) + payload


def make_jpeg() -> bytes:
    """SOI, JFIF, EXIF with a fake GPS tag, a quant table, then scan data and EOI."""
    return (
        b"\xff\xd8"
        + _segment(0xE0, b"JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00")
        + _segment(0xE1, b"Exif\x00\x00GPS 50.45N 30.52E")
        + _segment(0xDB, b"\x00" + bytes(64))
        + _segment(0xDA, b"\x01\x01\x00\x00\x3f\x00")
        + b"\x12\x34\x56"
        + b"\xff\xd9"
    )


@pytest.fixture
async def headers(client):
    return await auth_headers(client)


async def upload(client, headers, data: bytes, name="photo.png", content_type="image/png"):
    return await client.put(f"{ME}/avatar", files={"file": (name, data, content_type)}, headers=headers)


async def test_no_avatar_at_first(client, headers):
    me = (await client.get(ME, headers=headers)).json()
    assert me["avatar_kind"] == "none"
    assert me["avatar_preset"] is None
    resp = await client.get(f"{ME}/avatar", headers=headers)
    assert resp.status_code == 404
    assert resp.json()["error"]["code"] == "avatar_not_found"


async def test_presets_and_limits(client, headers):
    resp = await client.get(f"{API}/auth/avatar-presets", headers=headers)
    assert resp.status_code == 200
    body = resp.json()
    assert body["presets"][0] == "avatar_01"
    assert body["upload_formats"] == ["jpeg", "png"]
    assert body["upload_max_bytes"] == settings.AVATAR_MAX_BYTES


async def test_upload_png_strips_text_and_is_encrypted(client, headers):
    resp = await upload(client, headers, make_png())
    assert resp.status_code == 200, resp.text
    assert resp.json()["avatar_kind"] == "upload"

    photo = await client.get(f"{ME}/avatar", headers=headers)
    assert photo.status_code == 200
    assert photo.headers["content-type"] == "image/png"
    assert photo.content == make_png(with_text=False)
    stored = (await run_sql("SELECT encrypted_data FROM user_avatars")).scalar()
    assert b"IHDR" not in stored


async def test_upload_jpeg_strips_exif(client, headers):
    # The file name and declared type don't matter, the bytes do.
    resp = await upload(client, headers, make_jpeg(), name="photo.png", content_type="image/png")
    assert resp.status_code == 200

    photo = await client.get(f"{ME}/avatar", headers=headers)
    assert photo.headers["content-type"] == "image/jpeg"
    assert b"GPS" not in photo.content
    assert b"JFIF" in photo.content
    assert photo.content.endswith(b"\x12\x34\x56\xff\xd9")


async def test_upload_wrong_format(client, headers):
    resp = await upload(client, headers, b"GIF89a" + bytes(20), name="a.gif", content_type="image/gif")
    assert resp.status_code == 422
    assert resp.json()["error"]["code"] == "avatar_invalid_format"
    assert resp.json()["error"]["details"]["formats"] == ["jpeg", "png"]


async def test_upload_too_large(client, headers, monkeypatch):
    monkeypatch.setattr(settings, "AVATAR_MAX_BYTES", 50)
    resp = await upload(client, headers, make_png())
    assert resp.status_code == 413
    assert resp.json()["error"]["code"] == "avatar_too_large"
    assert (await client.get(ME, headers=headers)).json()["avatar_kind"] == "none"


async def test_preset_replaces_upload(client, headers):
    await upload(client, headers, make_png())
    resp = await client.put(f"{ME}/avatar/preset", json={"preset": "avatar_03"}, headers=headers)
    assert resp.status_code == 200
    assert resp.json()["avatar_kind"] == "preset"
    assert resp.json()["avatar_preset"] == "avatar_03"
    assert (await client.get(f"{ME}/avatar", headers=headers)).status_code == 404


async def test_unknown_preset(client, headers):
    resp = await client.put(f"{ME}/avatar/preset", json={"preset": "avatar_99"}, headers=headers)
    assert resp.status_code == 422
    assert resp.json()["error"]["code"] == "avatar_unknown_preset"


async def test_remove_avatar(client, headers):
    await upload(client, headers, make_png())
    assert (await client.delete(f"{ME}/avatar", headers=headers)).status_code == 204
    me = (await client.get(ME, headers=headers)).json()
    assert me["avatar_kind"] == "none"
    assert me["avatar_updated_at"] is None


async def test_photo_is_private(client, headers):
    await upload(client, headers, make_png())
    other = await auth_headers(client, email="other@example.com")
    assert (await client.get(f"{ME}/avatar", headers=other)).status_code == 404


def test_damaged_images_are_refused():
    with pytest.raises(images.InvalidImage):
        images.clean_image(make_png()[:30])
    with pytest.raises(images.InvalidImage):
        images.clean_image(b"\xff\xd8\xff\xe1\x00")
    with pytest.raises(images.InvalidImage):
        images.clean_image(b"plain text")
