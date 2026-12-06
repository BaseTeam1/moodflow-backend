"""Profile pictures: the preset collection, format checks and metadata stripping (US-06, US-07).

The format is taken from the file's first bytes, never from its name or the client's content type.
Metadata is removed because phone photos carry EXIF with the GPS location and the device. Without an
image library the pixels are kept as they are: only metadata segments (JPEG) and chunks (PNG) are dropped.
"""
import struct

# The client shows these from its own assets; the server only checks and stores the choice.
AVATAR_PRESETS = tuple(f"avatar_{i:02d}" for i in range(1, 13))

JPEG = "image/jpeg"
PNG = "image/png"

_PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
# JPEG APPn segments that carry metadata: APP1 (EXIF, XMP) .. APP15, and COM. APP0 (JFIF) and APP14 (Adobe,
# colour transform) stay because decoders need them.
_JPEG_DROP = {0xFE} | set(range(0xE1, 0xF0)) - {0xEE}
# PNG chunks with text, EXIF or timestamps.
_PNG_DROP = {b"tEXt", b"zTXt", b"iTXt", b"eXIf", b"tIME"}


class InvalidImage(ValueError):
    """Not a JPEG or PNG, or the file is damaged."""


def detect_type(data: bytes) -> str:
    if data.startswith(b"\xff\xd8\xff"):
        return JPEG
    if data.startswith(_PNG_SIGNATURE):
        return PNG
    raise InvalidImage("Only JPEG and PNG are supported")


def _strip_jpeg(data: bytes) -> bytes:
    out = bytearray(data[:2])  # SOI
    pos = 2
    while pos < len(data):
        if data[pos] != 0xFF:
            raise InvalidImage("Damaged JPEG")
        marker = data[pos + 1] if pos + 1 < len(data) else None
        if marker is None:
            raise InvalidImage("Damaged JPEG")
        if marker == 0xFF:  # fill byte
            pos += 1
            continue
        if marker == 0xDA or marker == 0xD9:  # start of scan / end of image: the rest is image data
            out += data[pos:]
            return bytes(out)
        if 0xD0 <= marker <= 0xD7 or marker == 0x01:  # markers without a length
            out += data[pos:pos + 2]
            pos += 2
            continue
        if pos + 4 > len(data):
            raise InvalidImage("Damaged JPEG")
        (length,) = struct.unpack(">H", data[pos + 2:pos + 4])
        end = pos + 2 + length
        if length < 2 or end > len(data):
            raise InvalidImage("Damaged JPEG")
        if marker not in _JPEG_DROP:
            out += data[pos:end]
        pos = end
    raise InvalidImage("Damaged JPEG")


def _strip_png(data: bytes) -> bytes:
    out = bytearray(_PNG_SIGNATURE)
    pos = len(_PNG_SIGNATURE)
    while pos + 8 <= len(data):
        (length,) = struct.unpack(">I", data[pos:pos + 4])
        kind = data[pos + 4:pos + 8]
        end = pos + 12 + length  # length + type + data + CRC
        if end > len(data):
            raise InvalidImage("Damaged PNG")
        if kind not in _PNG_DROP:
            out += data[pos:end]
        pos = end
        if kind == b"IEND":
            return bytes(out)
    raise InvalidImage("Damaged PNG")


def clean_image(data: bytes) -> tuple[str, bytes]:
    """(content type, the image without metadata). Raises InvalidImage."""
    content_type = detect_type(data)
    if content_type == JPEG:
        return content_type, _strip_jpeg(data)
    return content_type, _strip_png(data)
