"""Provider protocol adapters and untrusted-response validation.

This module deliberately contains no synchronous HTTP client.  It prepares requests
for :class:`QNetworkAccessManager` and turns the returned bytes into a small, common
result which the UI-facing service can consume.
"""

from __future__ import annotations

import base64
import binascii
import ipaddress
import json
import math
import re
import socket
from dataclasses import dataclass, field, replace
from enum import Enum
from typing import Any, Callable, Iterable, Mapping, Sequence
from urllib.parse import quote, urlsplit, urlunsplit
from uuid import uuid4

from PySide6.QtCore import QByteArray, QBuffer, QIODevice, Qt
from PySide6.QtGui import QImage, QImageReader, QPainter

from banana_prism.constants import (
    AIHUBMIX_IMAGES_URL,
    DEFAULT_OPENAI_COMPLEXITY,
    DEFAULT_OPENAI_QUALITY,
    MAX_IMAGE_PIXELS,
    MAX_RESPONSE_BYTES,
    OPENAI_COMPLEXITIES,
    OPENAI_EDITS_URL,
    OPENAI_GENERATIONS_URL,
    OPENAI_MASK_MAX_BYTES,
    OPENAI_PROMPT_MAX_CHARS,
    OPENAI_QUALITIES,
    OPENAI_SOURCE_MAX_BYTES,
    OPENROUTER_IMAGES_URL,
    output_dimensions,
    resolve_wire_model,
)

OPENROUTER_URL = "https://openrouter.ai/api/v1/chat/completions"
AIHUBMIX_URL = "https://aihubmix.com/gemini/v1beta"
_DATA_URI_RE = re.compile(
    r"data:(image/[a-zA-Z0-9.+-]+);base64,([^\s\"'<>]+)",
    re.IGNORECASE,
)
_SUPPORTED_FORMATS = {"png", "jpeg", "jpg", "webp", "bmp"}
_EDIT_BODY_TARGET_BYTES = 16 * 1024 * 1024
_WIRE_JPEG_QUALITY = 95
_MAX_WIRE_EDGE = 32_768
_ANNOTATION_PROMPT_COLORS = {
    "red": "bright red",
    "green": "bright green",
    "magenta": "bright magenta",
    "cyan": "bright cyan",
    "yellow": "banana-yellow",
}
_NAT64_WELL_KNOWN_PREFIX = ipaddress.ip_network("64:ff9b::/96")
_NAT64_LOCAL_USE_PREFIX = ipaddress.ip_network("64:ff9b:1::/48")


class Provider(str, Enum):
    OPENROUTER = "openrouter"
    AIHUBMIX = "aihubmix"
    OPENAI = "openai"


class ApiClientError(ValueError):
    """Base error safe to surface to the application."""


class ApiProtocolError(ApiClientError):
    """The provider returned a failed or malformed protocol response."""


class ImageValidationError(ApiClientError):
    """Returned image data failed strict validation."""


class UnsafeImageUrlError(ApiClientError):
    """A remote image URL could reach an unsafe network destination."""


@dataclass(frozen=True, slots=True)
class ApiRequest:
    provider: Provider
    url: str
    headers: Mapping[str, str] = field(repr=False)
    payload: Mapping[str, Any] = field(repr=False)
    aihubmix_media: bool = False
    multipart_body: bytes | None = field(default=None, repr=False)

    @property
    def body(self) -> bytes:
        if self.multipart_body is not None:
            return self.multipart_body
        return json.dumps(
            self.payload, ensure_ascii=False, separators=(",", ":")
        ).encode("utf-8")

    def content_authorization(self, url: str, task_id: str | None) -> str | None:
        """Authorize only this media task's documented, first-party content path."""
        if self.provider is not Provider.AIHUBMIX or not self.aihubmix_media or not task_id:
            return None
        source, target, official = map(urlsplit, (self.url, url, AIHUBMIX_IMAGES_URL))
        official_authorities = {official.netloc, f"{official.netloc}:443"}
        if any(p.scheme != "https" or p.netloc.lower() not in official_authorities
               for p in (source, target)) or source.path != official.path:
            return None
        # Never run a credential through percent decoding, path normalization,
        # query forwarding, a proxy's origin, or another task's content route.
        if "?" in url or "#" in url:
            return None
        match = re.fullmatch(
            r"/ai/v1/images/([A-Za-z0-9_-][A-Za-z0-9._~-]*)/content/[A-Za-z0-9_-][A-Za-z0-9._~-]*",
            target.path,
        )
        if match and match[1] == task_id:
            return self.headers.get("Authorization")
        return None


@dataclass(frozen=True, slots=True)
class ValidatedImage:
    data: bytes = field(repr=False)
    mime_type: str
    fmt: str
    width: int
    height: int


@dataclass(frozen=True, slots=True)
class ApiResult:
    text: str = ""
    image: ValidatedImage | None = None
    remote_image_url: str | None = None
    input_tokens: int = 0
    output_tokens: int = 0
    aihubmix_task_id: str | None = None  # scopes authenticated content downloads


@dataclass(frozen=True, slots=True)
class _ImageCandidate:
    value: str
    mime_type: str | None = None


def _provider(value: Provider | str) -> Provider:
    try:
        return value if isinstance(value, Provider) else Provider(value.strip().lower())
    except (AttributeError, ValueError) as exc:
        raise ApiClientError(f"Unsupported API provider: {value!r}") from exc


def _require_https_api_url(url: str) -> str:
    if not isinstance(url, str) or re.search(r"[\\\x00-\x20\x7f]", url):
        raise ApiClientError("API endpoint contains unsupported URL components")
    try:
        parsed = urlsplit(url)
        port = parsed.port
    except ValueError as exc:
        raise ApiClientError("Invalid API endpoint") from exc
    if parsed.scheme.lower() != "https" or not parsed.hostname:
        raise ApiClientError("API endpoint must be an absolute HTTPS URL")
    if parsed.username is not None or parsed.password is not None or parsed.fragment or port == 0:
        raise ApiClientError("API endpoint contains unsupported URL components")
    return url


def _validate_api_key(api_key: str) -> str:
    key = api_key.strip()
    if not key:
        raise ApiClientError("API key is required")
    if "\r" in key or "\n" in key:
        raise ApiClientError("API key contains invalid header characters")
    return key


def _edit_instruction(annotation_color: str) -> tuple[str, str]:
    color = _ANNOTATION_PROMPT_COLORS.get(str(annotation_color).strip().lower())
    if color is None:
        raise ApiClientError(f"Unsupported annotation color: {annotation_color!r}")
    system = f"""You are a precise, non-destructive image editor.

You receive exactly TWO images:
  IMAGE 1 — ORIGINAL: the image to edit.
  IMAGE 2 — ANNOTATION GUIDE: a pixel-aligned copy with translucent {color} marks.

Apply the user's requested changes only inside the selected regions.
The colored marks in IMAGE 2 define the complete editable region. Treat IMAGE 1
as the source of truth for all unmarked content. The final image must contain no
annotation borders, tint, or guide marks.
Preserve every unselected pixel as closely as possible, including layout, text,
colors, style, and composition. Return a complete natural image, not a guide or
an explanation-only response."""
    annotation_label = (
        f"IMAGE 2 — ANNOTATION GUIDE ({color} overlay = region to edit)."
    )
    return system, annotation_label


def _mime_alias(value: str) -> str:
    value = value.lower().split(";", 1)[0].strip()
    return "image/jpeg" if value in {"image/jpg", "image/jpeg"} else value


def validate_image_bytes(
    data: bytes | bytearray | memoryview,
    declared_mime: str | None = None,
    *,
    max_bytes: int = MAX_RESPONSE_BYTES,
    max_pixels: int = MAX_IMAGE_PIXELS,
) -> ValidatedImage:
    """Verify an image's format, dimensions and full validity."""
    validated, _ = _read_image(data, declared_mime, max_bytes=max_bytes, max_pixels=max_pixels)
    return validated


def _read_image(
    data: bytes | bytearray | memoryview,
    declared_mime: str | None = None,
    *,
    max_bytes: int = MAX_RESPONSE_BYTES,
    max_pixels: int = MAX_IMAGE_PIXELS,
    auto_transform: bool = False,
) -> tuple[ValidatedImage, QImage]:
    raw = bytes(data)
    if not raw:
        raise ImageValidationError("Image payload is empty")
    if len(raw) > max_bytes:
        raise ImageValidationError(f"Image exceeds the {max_bytes}-byte limit")

    device = QBuffer()
    device.setData(QByteArray(raw))
    if not device.open(QIODevice.OpenModeFlag.ReadOnly):
        raise ImageValidationError("Could not open image data")
    reader = QImageReader(device)
    reader.setDecideFormatFromContent(True)
    reader.setAutoTransform(auto_transform)
    fmt = bytes(reader.format()).decode("ascii", "ignore").lower()
    if fmt == "jpg":
        fmt = "jpeg"
    if fmt not in _SUPPORTED_FORMATS or not reader.canRead():
        raise ImageValidationError("Unsupported or malformed image data")
    size = reader.size()
    width, height = size.width(), size.height()
    if width <= 0 or height <= 0:
        raise ImageValidationError("Image dimensions are invalid")
    if width * height > max_pixels:
        raise ImageValidationError(f"Image exceeds the {max_pixels}-pixel limit")
    decoded = reader.read()
    if decoded.isNull():
        raise ImageValidationError("Image decoder rejected the payload")

    mime = {
        "png": "image/png",
        "jpeg": "image/jpeg",
        "webp": "image/webp",
        "bmp": "image/bmp",
    }[fmt]
    if declared_mime and _mime_alias(declared_mime) != mime:
        raise ImageValidationError(
            f"Declared image type {_mime_alias(declared_mime)!r} does not match {mime!r}"
        )
    return ValidatedImage(raw, mime, fmt, decoded.width(), decoded.height()), decoded


def decode_base64_image(
    encoded: str,
    declared_mime: str | None = None,
    *,
    max_bytes: int = MAX_RESPONSE_BYTES,
    max_pixels: int = MAX_IMAGE_PIXELS,
) -> ValidatedImage:
    if not isinstance(encoded, str) or not encoded:
        raise ImageValidationError("Image base64 payload is empty")
    # Reject whitespace and non-alphabet bytes instead of silently normalizing them.
    max_encoded = 4 * math.ceil(max_bytes / 3) + 4
    if len(encoded) > max_encoded:
        raise ImageValidationError("Encoded image exceeds the configured size limit")
    try:
        raw = base64.b64decode(encoded.encode("ascii"), validate=True)
    except (UnicodeEncodeError, binascii.Error, ValueError) as exc:
        raise ImageValidationError("Image payload is not strict base64") from exc
    return validate_image_bytes(
        raw, declared_mime, max_bytes=max_bytes, max_pixels=max_pixels
    )


def _provider_input_image(data: bytes) -> ValidatedImage:
    """Return an API-supported image, losslessly transcoding BMP to PNG."""

    image = validate_image_bytes(data)
    if image.fmt in {"png", "jpeg", "webp"}:
        return image
    decoded = QImage.fromData(image.data)
    target = QByteArray()
    buffer = QBuffer(target)
    if decoded.isNull() or not buffer.open(QIODevice.OpenModeFlag.WriteOnly):
        raise ImageValidationError("Could not normalize input image")
    if not decoded.save(buffer, "PNG"):
        raise ImageValidationError("Could not normalize input image as PNG")
    return validate_image_bytes(bytes(target), "image/png")


def _decode_wire_image(image: ValidatedImage) -> QImage:
    """Decode provider input with metadata orientation applied exactly once."""

    device = QBuffer()
    device.setData(QByteArray(image.data))
    if not device.open(QIODevice.OpenModeFlag.ReadOnly):
        raise ImageValidationError("Could not open provider input image")
    reader = QImageReader(device)
    reader.setDecideFormatFromContent(True)
    reader.setAutoTransform(True)
    decoded = reader.read()
    if decoded.isNull():
        raise ImageValidationError("Could not decode provider input image")
    return decoded


def _encode_wire_jpeg(
    image: QImage,
    width: int,
    height: int,
) -> ValidatedImage:
    """Encode a detached JPEG wire copy without changing the caller's image."""

    if width <= 0 or height <= 0:
        raise ImageValidationError("Wire image dimensions are invalid")
    scaled = image
    if image.width() != width or image.height() != height:
        scaled = image.scaled(
            width,
            height,
            Qt.AspectRatioMode.IgnoreAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
        if scaled.isNull():
            raise ImageValidationError("Could not resize provider input image")

    # JPEG has no alpha channel.  Composite both the original and its guide on
    # the same white background so transparent pixels cannot acquire different
    # RGB values and shift the apparent edit region.
    flattened = QImage(width, height, QImage.Format.Format_RGB32)
    if flattened.isNull():
        raise ImageValidationError("Could not allocate provider input image")
    flattened.fill(Qt.GlobalColor.white)
    painter = QPainter(flattened)
    try:
        painter.drawImage(0, 0, scaled)
    finally:
        painter.end()

    target = QByteArray()
    buffer = QBuffer(target)
    if not buffer.open(QIODevice.OpenModeFlag.WriteOnly):
        raise ImageValidationError("Could not encode provider input image")
    if not flattened.save(buffer, "JPEG", _WIRE_JPEG_QUALITY):
        raise ImageValidationError("Could not encode provider input image as JPEG")
    return validate_image_bytes(bytes(target), "image/jpeg")


def _fit_edit_wire_request(
    original: ValidatedImage,
    annotation: ValidatedImage,
    request_factory: Callable[[ValidatedImage, ValidatedImage], ApiRequest],
) -> ApiRequest:
    """Return a two-image edit request bounded to the provider wire budget.

    Both inputs are always encoded from their full-resolution decoded sources at
    the same dimensions.  JPEG quality stays at 95; only when the complete JSON
    request would exceed 16 MiB are both images scaled by the same factor.  The
    local source bytes and the lossless annotation/mask retained by ``EditRequest``
    are never modified.
    """

    original_image = _decode_wire_image(original)
    annotation_image = _decode_wire_image(annotation)
    if original_image.size() != annotation_image.size():
        raise ImageValidationError(
            "Annotation guide dimensions must match the oriented original image"
        )

    source_width = original_image.width()
    source_height = original_image.height()
    # JPEG encoders have a finite dimension range.  A longest-edge cap also
    # avoids doing a doomed full-size encode for extremely panoramic inputs;
    # the paired images still use one exact scale transform.
    scale = min(1.0, _MAX_WIRE_EDGE / max(source_width, source_height))
    previous_dimensions: tuple[int, int] | None = None

    for _attempt in range(20):
        width = max(1, round(source_width * scale))
        height = max(1, round(source_height * scale))
        dimensions = (width, height)
        if dimensions == previous_dimensions:
            # Rounding can otherwise keep a very thin edge unchanged forever.
            if dimensions == (1, 1):
                break
            longest = max(width, height)
            next_longest = max(1, longest - 1)
            scale *= next_longest / longest
            continue
        previous_dimensions = dimensions
        wire_original = _encode_wire_jpeg(
            original_image,
            width,
            height,
        )
        wire_annotation = _encode_wire_jpeg(
            annotation_image,
            width,
            height,
        )
        candidate = request_factory(wire_original, wire_annotation)
        body_size = len(candidate.body)
        if body_size <= _EDIT_BODY_TARGET_BYTES:
            return candidate

        if dimensions == (1, 1):
            break
        # Encoded JPEG size is approximately proportional to pixel count.  A
        # small safety margin normally reaches the target in one resize while
        # the 0.90 cap guarantees progress for prompt-heavy requests.
        estimated = math.sqrt(_EDIT_BODY_TARGET_BYTES / body_size) * 0.96
        next_scale = scale * min(0.90, max(0.01, estimated))
        if next_scale >= scale:
            next_scale = scale * 0.90
        scale = next_scale

    raise ApiClientError(
        "Edit request exceeds the 16 MiB upload limit even at the smallest "
        "usable wire dimensions"
    )


def validate_remote_image_url_syntax(url: str) -> tuple[str, int]:
    """Validate URL syntax and literal hosts without performing DNS."""

    if not isinstance(url, str) or len(url) > 4096 or re.search(r"[\\\x00-\x20\x7f]", url):
        raise UnsafeImageUrlError("Remote image URL is invalid")
    try:
        parsed = urlsplit(url)
        port = parsed.port
    except ValueError as exc:
        raise UnsafeImageUrlError("Remote image URL is invalid") from exc
    if parsed.scheme.lower() != "https" or not parsed.hostname:
        raise UnsafeImageUrlError("Remote images must use an absolute HTTPS URL")
    if parsed.username is not None or parsed.password is not None or parsed.fragment or port == 0:
        raise UnsafeImageUrlError("Remote image URL contains unsafe components")
    port = port or 443
    host = parsed.hostname.rstrip(".").lower()
    if host == "localhost" or host.endswith(".localhost"):
        raise UnsafeImageUrlError("Localhost image URLs are not allowed")
    try:
        literal = ipaddress.ip_address(host.split("%", 1)[0])
    except ValueError:
        pass
    else:
        ensure_public_addresses([str(literal)])
    return host, port


def ensure_public_addresses(addresses: Iterable[str]) -> tuple[str, ...]:
    checked: list[str] = []
    for value in addresses:
        try:
            address = ipaddress.ip_address(value.split("%", 1)[0])
        except ValueError as exc:
            raise UnsafeImageUrlError("DNS returned an invalid address") from exc
        embedded = []
        is_nat64 = False
        if isinstance(address, ipaddress.IPv6Address):
            embedded.extend(
                candidate
                for candidate in (address.ipv4_mapped, address.sixtofour)
                if candidate is not None
            )
            if address.teredo:
                embedded.extend(address.teredo)
            packed = address.packed
            if address in _NAT64_WELL_KNOWN_PREFIX:
                is_nat64 = True
                embedded.append(ipaddress.IPv4Address(packed[-4:]))
            elif address in _NAT64_LOCAL_USE_PREFIX:
                is_nat64 = True
                # RFC 6052's /48 layout puts the first two IPv4 octets at
                # bytes 6..7, the reserved ``u`` octet at byte 8, and the
                # remaining two octets at bytes 9..10.  Some DNS64 stacks use
                # the simpler last-32-bits form with this local-use prefix;
                # inspect that form as well when its intervening bytes are 0.
                if packed[8] == 0 and not any(packed[11:]):
                    embedded.append(
                        ipaddress.IPv4Address(packed[6:8] + packed[9:11])
                    )
                if not any(packed[6:12]):
                    embedded.append(ipaddress.IPv4Address(packed[-4:]))
        # ipaddress classifies the standardized NAT64 prefixes as reserved.
        # Their safety is determined by the embedded destination instead; an
        # unrecognized local-use layout is rejected rather than guessed.
        if is_nat64 and not embedded:
            raise UnsafeImageUrlError(
                "Remote image host uses an unsupported NAT64 address layout"
            )
        inspected = embedded if is_nat64 else [address, *embedded]
        if any(
            not candidate.is_global
            or candidate.is_private
            or candidate.is_loopback
            or candidate.is_link_local
            or candidate.is_multicast
            or candidate.is_reserved
            or candidate.is_unspecified
            for candidate in inspected
        ):
            raise UnsafeImageUrlError(
                "Remote image host resolves to a non-public address"
            )
        checked.append(str(address))
    if not checked:
        raise UnsafeImageUrlError("Remote image host did not resolve")
    return tuple(checked)


def validate_remote_image_url(
    url: str,
    *,
    resolver: Callable[..., Sequence[tuple[Any, ...]]] = socket.getaddrinfo,
) -> tuple[str, ...]:
    """Synchronous validator intended for tests and non-event-loop callers.

    ``ImageService`` uses Qt's asynchronous resolver instead.
    """

    host, port = validate_remote_image_url_syntax(url)
    try:
        records = resolver(host, port, type=socket.SOCK_STREAM)
    except (OSError, socket.gaierror) as exc:
        raise UnsafeImageUrlError("Remote image host could not be resolved") from exc
    addresses = [record[4][0] for record in records if len(record) >= 5 and record[4]]
    return ensure_public_addresses(addresses)


def _openai_fields(
    model_id: str,
    prompt: str,
    image_size: str,
    aspect_ratio: str,
    *,
    quality: str,
    complexity: str,
    custom_dimensions: tuple[int, int] | None,
) -> dict[str, str | int]:
    model = resolve_wire_model("openai", model_id)
    if model is None:
        raise ApiClientError("Unsupported OpenAI image model")
    if not isinstance(prompt, str) or not prompt.strip():
        raise ApiClientError("Prompt is required")
    if len(prompt) > OPENAI_PROMPT_MAX_CHARS:
        raise ApiClientError("OpenAI image prompt exceeds 32000 characters")
    dimensions = (
        output_dimensions("openai", image_size, aspect_ratio, custom_dimensions=custom_dimensions)
        if image_size in model.supported_sizes
        else None
    )
    if dimensions is None:
        raise ApiClientError("Unsupported OpenAI image size or aspect ratio")
    if quality not in OPENAI_QUALITIES:
        raise ApiClientError("Unsupported OpenAI image quality")
    if complexity not in OPENAI_COMPLEXITIES:
        raise ApiClientError("Unsupported OpenAI image complexity")
    width, height = dimensions
    return {
        "model": model.key,
        "prompt": prompt,
        "size": f"{width}x{height}",
        "quality": quality,
        "complexity": complexity,
        "output_format": "png",
        "n": 1,
    }


def _openai_endpoint(api_url: str | None, expected: str) -> str:
    if api_url is not None and api_url != expected:
        raise ApiClientError("OpenAI Images requires its fixed official endpoint")
    return expected


def _encode_openai_png(image: QImage, *, limit: int, role: str) -> bytes:
    encoded = QByteArray()
    buffer = QBuffer(encoded)
    if not buffer.open(QIODevice.OpenModeFlag.WriteOnly) or not image.save(buffer, "PNG"):
        raise ImageValidationError(f"Could not encode OpenAI {role} as PNG")
    if encoded.size() >= limit:
        raise ImageValidationError(f"OpenAI {role} PNG exceeds the upload size limit")
    return bytes(encoded)


def _openai_edit_images(original: bytes, mask: bytes | None) -> tuple[bytes, bytes]:
    if not mask:
        raise ImageValidationError("OpenAI edit requires a selection mask")
    if len(original) >= OPENAI_SOURCE_MAX_BYTES:
        raise ImageValidationError("OpenAI source PNG exceeds the upload size limit")
    _, source = _read_image(original, max_bytes=OPENAI_SOURCE_MAX_BYTES - 1, auto_transform=True)
    _, selection = _read_image(mask, "image/png")
    if selection.size() != source.size():
        raise ImageValidationError("OpenAI selection mask dimensions must match the oriented source")
    if selection.hasAlphaChannel() or not selection.isGrayscale():
        raise ImageValidationError("OpenAI selection mask must be a binary grayscale PNG")

    # The editor's authoritative mask has white for editable pixels. Ignore
    # scanline padding (e.g. odd widths), require a non-empty selection, then
    # invert coverage for OpenAI: 0 edits, 255 protects.
    selection = selection.convertToFormat(QImage.Format.Format_Grayscale8)
    if selection.isNull():
        raise ImageValidationError("Could not normalize OpenAI selection mask")
    pixels = selection.constBits()
    stride = selection.bytesPerLine()
    width = selection.width()
    has_selection = False
    for offset in range(0, stride * selection.height(), stride):
        row = bytes(pixels[offset : offset + width])
        if row.translate(None, b"\x00\xff"):
            raise ImageValidationError("OpenAI selection mask must be a binary grayscale PNG")
        has_selection |= b"\xff" in row
    if not has_selection:
        raise ImageValidationError("OpenAI selection mask has no editable pixels")
    del pixels

    source_png = _encode_openai_png(source, limit=OPENAI_SOURCE_MAX_BYTES, role="source")
    del source
    selection.invertPixels()
    if not selection.reinterpretAsFormat(QImage.Format.Format_Alpha8):
        raise ImageValidationError("Could not normalize OpenAI selection mask")
    alpha_mask = QImage(selection.size(), QImage.Format.Format_RGBA8888)
    if alpha_mask.isNull():
        raise ImageValidationError("Could not normalize OpenAI selection mask")
    alpha_mask.fill(Qt.GlobalColor.black)
    alpha_mask.setAlphaChannel(selection)
    mask_png = _encode_openai_png(alpha_mask, limit=OPENAI_MASK_MAX_BYTES, role="mask")
    return source_png, mask_png


def _openai_multipart(
    fields: Mapping[str, str | int], source_png: bytes, mask_png: bytes
) -> tuple[str, bytes]:
    boundary = f"BananaPrism-{uuid4().hex}"
    parts: list[bytes] = []
    for name, value in fields.items():
        parts.extend((
            f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n'.encode("ascii"),
            str(value).encode("utf-8"),
            b"\r\n",
        ))
    for name, data in (("image", source_png), ("mask", mask_png)):
        parts.extend((
            (f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"; '
             f'filename="{name}.png"\r\nContent-Type: image/png\r\n\r\n').encode("ascii"),
            data,
            b"\r\n",
        ))
    parts.append(f"--{boundary}--\r\n".encode("ascii"))
    return f"multipart/form-data; boundary={boundary}", b"".join(parts)


class ApiClient:
    """Build exact provider payloads and normalize their response variants."""

    @staticmethod
    def build_generation_request(
        *,
        provider: Provider | str,
        api_key: str,
        model_id: str,
        prompt: str,
        image_size: str,
        aspect_ratio: str,
        api_url: str | None = None,
        quality: str = DEFAULT_OPENAI_QUALITY,
        complexity: str = DEFAULT_OPENAI_COMPLEXITY,
        custom_dimensions: tuple[int, int] | None = None,
    ) -> ApiRequest:
        selected = _provider(provider)
        key = _validate_api_key(api_key)
        if selected is Provider.OPENAI:
            url = _openai_endpoint(api_url, OPENAI_GENERATIONS_URL)
            fields = _openai_fields(
                model_id, prompt, image_size, aspect_ratio,
                quality=quality, complexity=complexity, custom_dimensions=custom_dimensions,
            )
            headers = {"Authorization": f"Bearer {key}", "Content-Type": "application/json"}
            return ApiRequest(selected, url, headers, fields)

        model = resolve_wire_model(selected.value, model_id)
        if model is None:
            raise ApiClientError(f"Unsupported model ID for {selected.value}: {model_id!r}")
        if not isinstance(prompt, str) or not prompt.strip():
            raise ApiClientError("Prompt is required")
        if image_size not in model.supported_sizes:
            raise ApiClientError(f"Unsupported image size for {model.short_name}: {image_size}")
        if not aspect_ratio:
            raise ApiClientError("Image size and aspect ratio are required")

        if selected is Provider.OPENROUTER:
            headers = {
                "Authorization": f"Bearer {key}",
                "Content-Type": "application/json",
                "HTTP-Referer": "https://github.com/doudou03015/BananaPrism",
                "X-OpenRouter-Title": "BananaPrism",
            }
            # OpenRouter's Chat Completions compatibility path currently rejects
            # 4K for the GA Gemini image slug even though the dedicated Images
            # API advertises that exact slug and resolution as supported.  Keep
            # Chat for 1K/2K (it can return explanatory text), while routing 4K
            # explicitly through the capability-aware Images API.  The requested
            # model and resolution are preserved; there is no preview-model swap
            # or silent downgrade.
            if image_size == "4K":
                url = ApiClient._openrouter_images_url(api_url or OPENROUTER_URL)
                payload: Mapping[str, Any] = {
                    "model": model_id,
                    "prompt": prompt,
                    "resolution": image_size,
                    "aspect_ratio": aspect_ratio,
                    "n": 1,
                }
                return ApiRequest(selected, url, headers, payload)

            url = _require_https_api_url(api_url or OPENROUTER_URL)
            payload: Mapping[str, Any] = {
                "model": model_id,
                "modalities": ["image", "text"],
                "messages": [{"role": "user", "content": prompt}],
                "image_config": {
                    "aspect_ratio": aspect_ratio,
                    "image_size": image_size,
                },
            }
            return ApiRequest(selected, url, headers, payload)

        if model.aihubmix_media:
            # A custom gateway's key belongs only to the configured origin. Do
            # not rewrite e.g. api.aihubmix.com or a proxy to aihubmix.com.
            base = urlsplit(_require_https_api_url(api_url or AIHUBMIX_IMAGES_URL))
            url = urlunsplit(base._replace(path=urlsplit(AIHUBMIX_IMAGES_URL).path, query="", fragment=""))
            headers = {"Content-Type": "application/json", "Authorization": f"Bearer {key}"}
            payload = {
                "model": model_id,
                "prompt": prompt,
                "aspect_ratio": aspect_ratio,
                "resolution": image_size,
                "n": 1,
            }
            return ApiRequest(selected, url, headers, payload, aihubmix_media=True)

        url = ApiClient._aihubmix_native_url(api_url or AIHUBMIX_URL, model_id)
        headers = {"Content-Type": "application/json", "x-goog-api-key": key}
        payload = {
            "contents": [{"role": "user", "parts": [{"text": prompt}]}],
            "generationConfig": {
                "responseModalities": ["IMAGE", "TEXT"],
                "imageConfig": {
                    "aspectRatio": aspect_ratio,
                    # Gemini Native rejects lowercase values such as ``4k``.
                    "imageSize": image_size,
                },
            },
        }
        return ApiRequest(selected, url, headers, payload)

    @staticmethod
    def build_edit_request(
        *,
        provider: Provider | str,
        api_key: str,
        model_id: str,
        edit_prompt: str,
        original_image: bytes,
        annotated_image: bytes | None = None,
        selection_mask: bytes | None = None,
        annotation_color: str = "red",
        image_size: str,
        aspect_ratio: str,
        api_url: str | None = None,
        quality: str = DEFAULT_OPENAI_QUALITY,
        complexity: str = DEFAULT_OPENAI_COMPLEXITY,
        custom_dimensions: tuple[int, int] | None = None,
    ) -> ApiRequest:
        selected = _provider(provider)
        if selected is Provider.OPENAI:
            key = _validate_api_key(api_key)
            url = _openai_endpoint(api_url, OPENAI_EDITS_URL)
            fields = _openai_fields(
                model_id, edit_prompt, image_size, aspect_ratio,
                quality=quality, complexity=complexity, custom_dimensions=custom_dimensions,
            )
            source_png, mask_png = _openai_edit_images(original_image, selection_mask)
            content_type, body = _openai_multipart(fields, source_png, mask_png)
            headers = {"Authorization": f"Bearer {key}", "Content-Type": content_type}
            return ApiRequest(selected, url, headers, fields, multipart_body=body)

        original = _provider_input_image(original_image)
        if not annotated_image:
            raise ImageValidationError("Annotation guide is required")
        annotation = _provider_input_image(annotated_image)
        mask = validate_image_bytes(selection_mask) if selection_mask else None
        if annotation.fmt != "png":
            raise ImageValidationError("Annotation guide must be a lossless PNG")
        if mask is not None:
            if mask.fmt != "png":
                raise ImageValidationError("Selection mask must be a lossless PNG")
            if (mask.width, mask.height) != (annotation.width, annotation.height):
                raise ImageValidationError(
                    "Selection mask dimensions must match the annotation guide"
                )
        system_prompt, annotation_label = _edit_instruction(annotation_color)
        combined = (
            "[System instruction]\n"
            f"{system_prompt}\n\n"
            "[User edit request]\n"
            f"{edit_prompt}"
        )
        if not edit_prompt.strip():
            raise ApiClientError("Edit prompt is required")

        request = ApiClient.build_generation_request(
            provider=selected,
            api_key=api_key,
            model_id=model_id,
            prompt=combined,
            image_size=image_size,
            aspect_ratio=aspect_ratio,
            api_url=api_url,
        )
        def build_wire_request(
            wire_original: ValidatedImage,
            wire_annotation: ValidatedImage,
        ) -> ApiRequest:
            original_uri = (
                f"data:{wire_original.mime_type};base64,"
                f"{base64.b64encode(wire_original.data).decode('ascii')}"
            )
            annotation_uri = (
                f"data:{wire_annotation.mime_type};base64,"
                f"{base64.b64encode(wire_annotation.data).decode('ascii')}"
            )

            payload = dict(request.payload)
            if "prompt" in payload:
                # Both Images APIs receive the same ordered JPEG pair. The
                # lossless local mask defines the guide, not a third reference.
                payload["prompt"] = (
                    f"{combined}\n\n"
                    "[Reference mapping]\n"
                    "IMAGE 1 — ORIGINAL.\n"
                    f"{annotation_label}"
                )
                if request.aihubmix_media:
                    payload["images"] = [original_uri, annotation_uri]
                else:
                    payload["input_references"] = [
                        {"type": "image_url", "image_url": {"url": uri}}
                        for uri in (original_uri, annotation_uri)
                    ]
            elif selected is Provider.OPENROUTER:
                payload["messages"] = [
                    {
                        "role": "user",
                        "content": [
                            {"type": "text", "text": combined},
                            {"type": "image_url", "image_url": {"url": original_uri}},
                            {"type": "text", "text": annotation_label},
                            {"type": "image_url", "image_url": {"url": annotation_uri}},
                        ],
                    }
                ]
            else:
                payload["contents"] = [
                    {
                        "role": "user",
                        "parts": [
                            {"text": combined},
                            {
                                "inlineData": {
                                    "mimeType": wire_original.mime_type,
                                    "data": base64.b64encode(
                                        wire_original.data
                                    ).decode("ascii"),
                                }
                            },
                            {"text": annotation_label},
                            {
                                "inlineData": {
                                    "mimeType": wire_annotation.mime_type,
                                    "data": base64.b64encode(
                                        wire_annotation.data
                                    ).decode("ascii"),
                                }
                            },
                        ],
                    }
                ]
            return replace(request, payload=payload)

        return _fit_edit_wire_request(original, annotation, build_wire_request)

    @staticmethod
    def _openrouter_images_url(api_url: str) -> str:
        """Return the same-origin Images API URL for an OpenRouter chat URL.

        Presets may point at an OpenRouter-compatible proxy.  Never move a
        credential to a different origin: translate only the conventional
        ``/chat/completions`` suffix on the configured HTTPS endpoint.
        """

        base = urlsplit(_require_https_api_url(api_url))
        path = base.path.rstrip("/")
        if path.endswith("/images"):
            return base._replace(path=path).geturl()
        if path.endswith("/chat/completions"):
            path = path[: -len("/chat/completions")] + "/images"
            return base._replace(path=path).geturl()
        raise ApiClientError(
            "OpenRouter 4K requires an Images API URL or a Chat Completions URL"
        )

    @staticmethod
    def _aihubmix_native_url(api_url: str, model_id: str) -> str:
        base = urlsplit(_require_https_api_url(api_url))
        encoded_model = quote(model_id, safe="._-")
        return f"{base.scheme}://{base.netloc}/gemini/v1beta/models/{encoded_model}:streamGenerateContent"

    @staticmethod
    def parse_response(
        *,
        provider: Provider | str,
        body: bytes | bytearray | str,
        status_code: int,
        aihubmix_media: bool | None = None,
        max_response_bytes: int = MAX_RESPONSE_BYTES,
        max_image_pixels: int = MAX_IMAGE_PIXELS,
    ) -> ApiResult:
        selected = _provider(provider)
        raw = body.encode("utf-8") if isinstance(body, str) else bytes(body)
        if len(raw) > max_response_bytes:
            raise ApiProtocolError("API response exceeds the configured size limit")
        if int(status_code) != 200:
            detail = "" if selected is Provider.OPENAI else ApiClient._error_detail(raw)
            suffix = f": {detail}" if detail else ""
            raise ApiProtocolError(f"API returned HTTP {status_code}{suffix}")
        if selected is Provider.OPENAI:
            return ApiClient._parse_openai_image(raw, max_response_bytes, max_image_pixels)
        if aihubmix_media:
            try:
                task = json.loads(raw.decode("utf-8-sig"))
            except (UnicodeDecodeError, ValueError) as exc:
                raise ApiProtocolError("Expected an AiHubMix image task object") from exc
            return ApiClient._parse_image_task(task, max_response_bytes, max_image_pixels)
        documents = ApiClient._decode_documents(raw)
        if selected is Provider.AIHUBMIX and aihubmix_media is None and len(documents) == 1:
            task = documents[0]
            if "output" in task or "status" in task or task.get("object") == "image":
                return ApiClient._parse_image_task(task, max_response_bytes, max_image_pixels)
        ApiClient._raise_embedded_error(documents)
        text = ApiClient._extract_text(documents)
        input_tokens, output_tokens = ApiClient._extract_usage(documents, selected)

        first_error: ImageValidationError | UnsafeImageUrlError | None = None
        for candidates in ApiClient._candidate_strategies(documents):
            if not candidates:
                continue
            valid: list[ValidatedImage] = []
            remote_urls: list[str] = []
            for candidate in candidates:
                try:
                    if candidate.value.lower().startswith(("https://", "http://")):
                        validate_remote_image_url_syntax(candidate.value)
                        remote_urls.append(candidate.value)
                    else:
                        match = _DATA_URI_RE.fullmatch(candidate.value)
                        if match:
                            mime, encoded = match.groups()
                        else:
                            mime, encoded = candidate.mime_type, candidate.value
                        valid.append(
                            decode_base64_image(
                                encoded,
                                mime,
                                max_bytes=max_response_bytes,
                                max_pixels=max_image_pixels,
                            )
                        )
                except (ImageValidationError, UnsafeImageUrlError) as exc:
                    first_error = first_error or exc
            if valid:
                image = max(valid, key=lambda item: len(item.data))
                return ApiResult(text, image, None, input_tokens, output_tokens)
            if remote_urls:
                return ApiResult(text, None, remote_urls[0], input_tokens, output_tokens)

        if first_error:
            raise first_error
        return ApiResult(text=text, input_tokens=input_tokens, output_tokens=output_tokens)

    @staticmethod
    def _parse_openai_image(raw: bytes, max_bytes: int, max_pixels: int) -> ApiResult:
        try:
            result = json.loads(raw.decode("utf-8"))
        except (ValueError, RecursionError):
            raise ApiProtocolError("Expected an OpenAI Images JSON response") from None
        if not isinstance(result, dict) or result.get("error"):
            raise ApiProtocolError("Invalid OpenAI Images response")
        data = result.get("data")
        if not isinstance(data, list) or not data or not isinstance(data[0], dict):
            raise ApiProtocolError("OpenAI Images response did not contain an image")
        encoded = data[0].get("b64_json")
        if not isinstance(encoded, str) or not encoded:
            raise ApiProtocolError("OpenAI Images response did not contain a base64 image")
        try:
            image = decode_base64_image(
                encoded, "image/png", max_bytes=max_bytes, max_pixels=max_pixels
            )
        except ImageValidationError as exc:
            raise ApiProtocolError(str(exc)) from exc
        usage = result.get("usage")

        def count(name: str) -> int:
            value = usage.get(name) if isinstance(usage, dict) else None
            return value if type(value) is int and value >= 0 else 0

        return ApiResult(image=image, input_tokens=count("input_tokens"), output_tokens=count("output_tokens"))

    @staticmethod
    def _parse_image_task(task: Any, max_bytes: int, max_pixels: int) -> ApiResult:
        if not isinstance(task, dict) or task.get("object", "image") != "image":
            raise ApiProtocolError("Expected an AiHubMix image task object")
        status = task.get("status")
        if status != "completed" or task.get("error"):
            detail = ApiClient._embedded_error_message(task["error"]) if task.get("error") else ""
            raise ApiProtocolError(
                f"AiHubMix image task did not complete (status: {str(status)[:80]})"
                + (f": {detail}" if detail else "")
            )
        outputs = task.get("output")
        if not isinstance(outputs, list):
            raise ApiProtocolError("AiHubMix image task has no output array")
        remote_url = None
        for item in outputs:
            if not isinstance(item, dict) or item.get("type", "file") != "file":
                continue
            if item.get("b64_json"):
                mime = item.get("content_type")
                if mime is not None and not isinstance(mime, str):
                    raise ImageValidationError("Invalid image content type")
                image = decode_base64_image(
                    item["b64_json"], mime, max_bytes=max_bytes, max_pixels=max_pixels
                )
                return ApiResult(image=image)
            if remote_url is None and item.get("content_url"):
                remote_url = item["content_url"]
        if remote_url is not None:
            validate_remote_image_url_syntax(remote_url)
            task_id = task.get("id")
            return ApiResult(remote_image_url=remote_url,
                             aihubmix_task_id=task_id if isinstance(task_id, str) else None)
        raise ApiProtocolError("Completed AiHubMix image task returned no image output")

    @staticmethod
    def _decode_documents(raw: bytes) -> list[dict[str, Any]]:
        if not raw.strip():
            raise ApiProtocolError("API response is empty")
        try:
            text = raw.decode("utf-8-sig", "strict")
        except UnicodeDecodeError as exc:
            raise ApiProtocolError("API response is not valid UTF-8") from exc

        try:
            decoded = json.loads(text)
        except json.JSONDecodeError:
            decoded = None
        if decoded is not None:
            documents = ApiClient._flatten_document(decoded)
            if not documents:
                raise ApiProtocolError("API response contains no JSON objects")
            return documents

        documents: list[dict[str, Any]] = []
        pending_data: list[str] = []

        def add_json(value: str) -> None:
            value = value.strip()
            if not value or value == "[DONE]":
                return
            try:
                parsed = json.loads(value)
            except json.JSONDecodeError as exc:
                raise ApiProtocolError("Malformed NDJSON/SSE response") from exc
            documents.extend(ApiClient._flatten_document(parsed))

        def flush_data() -> None:
            nonlocal pending_data
            if not pending_data:
                return
            # Most APIs emit one JSON value per data line.  Standard SSE may split
            # one JSON value over several data lines, so support both forms.
            try:
                for value in pending_data:
                    add_json(value)
            except ApiProtocolError:
                add_json("\n".join(pending_data))
            pending_data = []

        for raw_line in text.splitlines():
            line = raw_line.strip()
            if not line:
                flush_data()
            elif line.startswith("data:"):
                pending_data.append(line[5:].lstrip())
            elif line.startswith(":") or line.startswith(("event:", "id:", "retry:")):
                continue
            else:
                flush_data()
                add_json(line)
        flush_data()
        if not documents:
            raise ApiProtocolError("API response contains no JSON objects")
        return documents

    @staticmethod
    def _flatten_document(value: Any) -> list[dict[str, Any]]:
        if isinstance(value, dict):
            return [value]
        if isinstance(value, list):
            if not all(isinstance(item, dict) for item in value):
                raise ApiProtocolError("JSON arrays must contain only objects")
            return list(value)
        raise ApiProtocolError("Top-level JSON response must be an object or array")

    @staticmethod
    def is_async_not_enabled(raw: bytes) -> bool:
        """Recognize the documented gateway error, not a substring in arbitrary text."""
        if len(raw) > 16_384:
            return False
        try:
            document = json.loads(raw)
        except (ValueError, RecursionError):
            return False
        error = document.get("error") if isinstance(document, dict) else None
        return isinstance(error, dict) and error.get("code") == "async_not_enabled"

    @staticmethod
    def _error_detail(raw: bytes) -> str:
        """Extract a bounded, single-line provider error without dumping payloads.

        Error bodies are untrusted and sometimes contain an HTML gateway page.
        Prefer the provider's structured message, then fall back to visible text;
        credential redaction is applied by ``ImageService`` because it owns the
        exact request credential.
        """

        value: Any = None
        try:
            value = json.loads(raw[:16_384].decode("utf-8", "replace"))
            error = value.get("error") if isinstance(value, dict) else None
            if isinstance(error, dict):
                value = (
                    error.get("message")
                    or error.get("detail")
                    or error.get("status")
                    or ""
                )
            elif error:
                value = error
            elif isinstance(value, dict):
                value = value.get("message") or value.get("detail") or ""
            else:
                value = ""
        except (ValueError, TypeError, RecursionError):
            value = raw[:4_096].decode("utf-8", "replace")

        text = re.sub(r"<[^>]{0,256}>", " ", str(value or ""))
        text = " ".join(text.replace("\x00", " ").split())
        return text[:300]

    @staticmethod
    def _raise_embedded_error(documents: Sequence[dict[str, Any]]) -> None:
        for document in documents:
            if document.get("error"):
                raise ApiProtocolError(ApiClient._embedded_error_message(document["error"]))
            # OpenRouter may return a provider failure on an individual choice
            # even when the outer HTTP response is 200 (including an SSE chunk).
            for collection_name in ("choices", "candidates"):
                collection = document.get(collection_name)
                if not isinstance(collection, list):
                    continue
                for item in collection:
                    if isinstance(item, dict) and item.get("error"):
                        raise ApiProtocolError(
                            ApiClient._embedded_error_message(item["error"])
                        )
            feedback = document.get("promptFeedback")
            if isinstance(feedback, dict) and feedback.get("blockReason"):
                raise ApiProtocolError(
                    f"Provider blocked the prompt: {feedback['blockReason']}"
                )

    @staticmethod
    def _embedded_error_message(error: Any) -> str:
        if isinstance(error, dict):
            error = (
                error.get("message")
                or error.get("detail")
                or error.get("status")
                or "Provider error"
            )
        return " ".join(str(error).replace("\x00", " ").split())[:500]

    @staticmethod
    def _choice_nodes(document: Mapping[str, Any]) -> Iterable[tuple[Mapping[str, Any], Mapping[str, Any]]]:
        choices = document.get("choices")
        if isinstance(choices, list):
            for choice in choices:
                if not isinstance(choice, dict):
                    continue
                node = choice.get("message") or choice.get("delta") or {}
                if isinstance(node, dict):
                    yield choice, node
        candidates = document.get("candidates")
        if isinstance(candidates, list):
            for candidate in candidates:
                if not isinstance(candidate, dict):
                    continue
                content = candidate.get("content") or {}
                if isinstance(content, dict):
                    yield candidate, content

    @staticmethod
    def _extract_text(documents: Sequence[dict[str, Any]]) -> str:
        pieces: list[str] = []
        for document in documents:
            for _choice, node in ApiClient._choice_nodes(document):
                content = node.get("content")
                if isinstance(content, str):
                    cleaned = _DATA_URI_RE.sub("", content)
                    if cleaned:
                        pieces.append(cleaned)
                elif isinstance(content, list):
                    for part in content:
                        if (
                            isinstance(part, dict)
                            and not part.get("thought")
                            and isinstance(part.get("text"), str)
                        ):
                            pieces.append(part["text"])
                for key in ("parts", "multi_mod_content"):
                    parts = node.get(key)
                    if isinstance(parts, list):
                        for part in parts:
                            if (
                                isinstance(part, dict)
                                and not part.get("thought")
                                and isinstance(part.get("text"), str)
                            ):
                                pieces.append(part["text"])
        return "".join(pieces).strip()

    @staticmethod
    def _extract_usage(
        documents: Sequence[dict[str, Any]], provider: Provider
    ) -> tuple[int, int]:
        del provider

        def token_count(value: Any) -> int:
            if isinstance(value, bool) or value is None:
                return 0
            try:
                parsed = int(value)
            except (TypeError, ValueError, OverflowError):
                return 0
            return parsed if 0 <= parsed <= 1_000_000_000_000 else 0

        input_tokens = output_tokens = 0
        for document in documents:
            usage = document.get("usage")
            if isinstance(usage, dict):
                input_tokens = max(
                    input_tokens, token_count(usage.get("prompt_tokens"))
                )
                output_tokens = max(
                    output_tokens, token_count(usage.get("completion_tokens"))
                )
            metadata = document.get("usageMetadata")
            if isinstance(metadata, dict):
                input_tokens = max(
                    input_tokens, token_count(metadata.get("promptTokenCount"))
                )
                output_tokens = max(
                    output_tokens, token_count(metadata.get("candidatesTokenCount"))
                )
        return input_tokens, output_tokens

    @staticmethod
    def _coerce_candidate(value: Any, mime: str | None = None) -> list[_ImageCandidate]:
        if isinstance(value, str):
            if value.startswith("data:image/") or value.lower().startswith(
                ("https://", "http://")
            ):
                return [_ImageCandidate(value, mime)]
            if mime and mime.lower().startswith("image/"):
                return [_ImageCandidate(value, mime)]
            return []
        # Drafts from Gemini thinking parts are not final outputs.
        if not isinstance(value, dict) or value.get("thought"):
            return []
        declared = (
            value.get("mime_type")
            or value.get("mimeType")
            or value.get("media_type")
            or mime
        )
        result: list[_ImageCandidate] = []
        for key in ("url", "data"):
            if key in value:
                result.extend(ApiClient._coerce_candidate(value[key], declared))
        for key in ("image_url", "image", "source", "inline_data", "inlineData"):
            if key in value:
                result.extend(ApiClient._coerce_candidate(value[key], declared))
        return result

    @staticmethod
    def _candidate_strategies(
        documents: Sequence[dict[str, Any]],
    ) -> Iterable[list[_ImageCandidate]]:
        # 1. OpenRouter's dedicated Images API: data[].b64_json/media_type.
        strategy: list[_ImageCandidate] = []
        for document in documents:
            data = document.get("data")
            if isinstance(data, list):
                for item in data:
                    if not isinstance(item, dict):
                        continue
                    encoded = item.get("b64_json")
                    if isinstance(encoded, str):
                        media_type = item.get("media_type")
                        strategy.append(
                            _ImageCandidate(
                                encoded,
                                media_type if isinstance(media_type, str) else None,
                            )
                        )
        yield strategy

        # 2. OpenRouter's message.images extension.
        strategy: list[_ImageCandidate] = []
        for document in documents:
            for _choice, node in ApiClient._choice_nodes(document):
                images = node.get("images")
                if isinstance(images, list):
                    for image in images:
                        strategy.extend(ApiClient._coerce_candidate(image))
        yield strategy

        # 3. Multimodal entries in message.content[].
        strategy = []
        for document in documents:
            for _choice, node in ApiClient._choice_nodes(document):
                content = node.get("content")
                if isinstance(content, list):
                    for part in content:
                        strategy.extend(ApiClient._coerce_candidate(part))
        yield strategy

        # 4. Data URI embedded in a string content response.
        strategy = []
        for document in documents:
            for _choice, node in ApiClient._choice_nodes(document):
                content = node.get("content")
                if isinstance(content, str):
                    strategy.extend(
                        _ImageCandidate(match.group(0), match.group(1))
                        for match in _DATA_URI_RE.finditer(content)
                    )
        yield strategy

        # 5. Image directly attached to a choice/candidate.
        strategy = []
        for document in documents:
            for choice, _node in ApiClient._choice_nodes(document):
                for key in ("image_url", "image"):
                    if key in choice:
                        strategy.extend(ApiClient._coerce_candidate(choice[key]))
        yield strategy

        # 6. OpenRouter multi_mod_content or Gemini native content.parts inlineData.
        strategy = []
        for document in documents:
            for _choice, node in ApiClient._choice_nodes(document):
                for key in ("multi_mod_content", "parts"):
                    parts = node.get(key)
                    if isinstance(parts, list):
                        for part in parts:
                            if isinstance(part, dict) and (
                                "inline_data" in part or "inlineData" in part
                            ):
                                strategy.extend(ApiClient._coerce_candidate(part))
        yield strategy


__all__ = [
    "AIHUBMIX_URL",
    "OPENROUTER_IMAGES_URL",
    "OPENROUTER_URL",
    "ApiClient",
    "ApiClientError",
    "ApiProtocolError",
    "ApiRequest",
    "ApiResult",
    "ImageValidationError",
    "Provider",
    "UnsafeImageUrlError",
    "ValidatedImage",
    "decode_base64_image",
    "ensure_public_addresses",
    "validate_image_bytes",
    "validate_remote_image_url",
    "validate_remote_image_url_syntax",
]
