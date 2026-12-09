from __future__ import annotations

import base64
import json
import random
import zlib
from email import policy
from email.message import EmailMessage
from email.parser import BytesParser
from hashlib import sha256
from io import BytesIO
from math import gcd

import pytest
from PIL import Image, ImageOps
from PySide6.QtCore import QByteArray, QBuffer, QIODevice
from PySide6.QtGui import QColor, QImage

from banana_prism.constants import MAX_RESPONSE_BYTES
from banana_prism.services import api_client
from banana_prism.services.api_client import (
    ApiClient,
    ApiClientError,
    ApiProtocolError,
    ApiRequest,
    ApiResult,
    Provider,
)


_GENERATIONS = "https://api.openai.com/v1/images/generations"
_EDITS = "https://api.openai.com/v1/images/edits"
_MODELS = ("gpt-image-2.6-flare", "gpt-image-2.6-sunburst")
_STANDARD_SIZES = [("1:1", "1024x1024"), ("3:2", "1536x1024"), ("2:3", "1024x1536")]
_PRESET_RATIOS = (
    "1:1", "3:2", "2:3", "16:9", "9:16", "4:3", "3:4", "5:4", "4:5",
    "2:1", "1:2", "21:9", "9:21", "3:1", "1:3",
)
_PRESET_EXAMPLES = {
    ("1K", "16:9"): "1536x864",
    ("1K", "21:9"): "1792x768",
    ("1K", "3:1"): "1536x512",
    ("2K", "16:9"): "2048x1152",
    ("2K", "1:1"): "2048x2048",
    ("4K", "16:9"): "3840x2160",
    ("4K", "9:16"): "2160x3840",
    ("4K", "1:1"): "2880x2880",
}
_KEY = "synthetic-openai-wire-key"
_PROMPT = "只修改选区 — prism\nPreserve everything else."
_PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
_SELECTED = {(4, 0), (1, 1), (3, 1), (0, 2)}


def _encode(image: QImage, fmt: str = "PNG", quality: int = -1) -> bytes:
    target = QByteArray()
    buffer = QBuffer(target)
    assert buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    assert image.save(buffer, fmt, quality)
    return bytes(target)


def _source_image() -> QImage:
    image = QImage(5, 3, QImage.Format.Format_ARGB32)
    for y in range(image.height()):
        for x in range(image.width()):
            alpha = 137 if (x, y) == (4, 1) else 255
            image.setPixelColor(x, y, QColor(30 + x * 35, 50 + y * 60, 70 + x * 20, alpha))
    return image


def _selection_png(width: int, height: int, selected: set[tuple[int, int]]) -> bytes:
    # Qt's canonical export is padded grayscale, not a color or alpha guide.
    mask = QImage(width, height, QImage.Format.Format_Grayscale8)
    mask.fill(0)
    for x, y in selected:
        mask.setPixelColor(x, y, QColor("white"))
    return _encode(mask)


def _generation(**overrides) -> ApiRequest:
    kwargs = dict(
        provider=Provider.OPENAI,
        api_key=_KEY,
        model_id=_MODELS[0],
        prompt=_PROMPT,
        image_size="1K",
        aspect_ratio="1:1",
    )
    return ApiClient.build_generation_request(**(kwargs | overrides))


@pytest.fixture
def edit_kwargs():
    return dict(
        provider="openai",
        api_key=_KEY,
        model_id=_MODELS[0],
        edit_prompt=_PROMPT,
        original_image=_encode(_source_image()),
        selection_mask=_selection_png(5, 3, _SELECTED),
        image_size="1K",
        aspect_ratio="1:1",
    )


def _multipart_parts(request: ApiRequest) -> dict[str, EmailMessage]:
    # Decode the actual wire bytes using the declared boundary, not adapter internals.
    content_type = request.headers["Content-Type"].encode("ascii")
    message = BytesParser(policy=policy.default).parsebytes(
        b"MIME-Version: 1.0\r\nContent-Type: " + content_type + b"\r\n\r\n" + request.body
    )
    assert message.get_content_type() == "multipart/form-data"
    assert message.get_boundary() and message.is_multipart() and not message.defects
    parts = {}
    for part in message.iter_parts():
        assert part.get_content_disposition() == "form-data"
        name = part.get_param("name", header="Content-Disposition")
        assert name and name not in parts
        parts[name] = part
    return parts


def _multipart_fields(parts: dict[str, EmailMessage]) -> dict[str, str]:
    return {
        name: part.get_payload(decode=True).decode("utf-8")
        for name, part in parts.items()
        if part.get_filename() is None
    }


def _openai_wire_fields(edit_kwargs, **overrides) -> dict[str, str | int]:
    fields = json.loads(_generation(**overrides).body)
    parts = _multipart_parts(ApiClient.build_edit_request(**(edit_kwargs | overrides)))
    assert parts.keys() == fields.keys() | {"image", "mask"}
    assert _multipart_fields(parts) == {name: str(value) for name, value in fields.items()}
    return fields


def _assert_openai_builders_reject(edit_kwargs, **overrides) -> None:
    with pytest.raises(ApiClientError):
        _generation(**overrides)
    with pytest.raises(ApiClientError):
        ApiClient.build_edit_request(**(edit_kwargs | overrides))


def _png_part(part: EmailMessage) -> bytes:
    assert part.get_filename()
    assert part.get_content_type() == "image/png"
    raw = part.get_payload(decode=True)
    assert raw.startswith(_PNG_SIGNATURE)
    return raw


def _assert_alpha_mask(raw: bytes, size: tuple[int, int], selected: set[tuple[int, int]]) -> None:
    assert raw[12:16] == b"IHDR" and raw[25] == 6  # PNG color type 6 is RGBA.
    image = QImage.fromData(raw, "PNG")
    assert not image.isNull() and image.hasAlphaChannel()
    assert (image.width(), image.height()) == size
    assert [[image.pixelColor(x, y).alpha() for x in range(size[0])] for y in range(size[1])] == [
        [0 if (x, y) in selected else 255 for x in range(size[0])] for y in range(size[1])
    ]


@pytest.mark.parametrize("model_id", _MODELS)
@pytest.mark.parametrize(("aspect_ratio", "size"), _STANDARD_SIZES)
def test_openai_generations_use_exact_json(model_id, aspect_ratio, size):
    request = _generation(model_id=model_id, aspect_ratio=aspect_ratio)

    assert request.provider is Provider.OPENAI and request.provider.value == "openai"
    assert request.url == _GENERATIONS
    assert request.headers["Authorization"] == f"Bearer {_KEY}"
    assert request.headers["Content-Type"].split(";", 1)[0] == "application/json"
    payload = json.loads(request.body)
    assert payload == {
        "model": model_id,
        "prompt": _PROMPT,
        "size": size,
        "quality": "auto",
        "complexity": "high",
        "output_format": "png",
        "n": 1,
    }
    assert type(payload["n"]) is int


@pytest.mark.parametrize("model_id", _MODELS)
@pytest.mark.parametrize("image_size", ["1K", "2K", "4K"])
@pytest.mark.parametrize("aspect_ratio", _PRESET_RATIOS)
def test_openai_presets_preserve_exact_aspect_and_stay_within_limits(
    edit_kwargs, model_id, image_size, aspect_ratio
):
    fields = _openai_wire_fields(
        edit_kwargs, model_id=model_id, image_size=image_size, aspect_ratio=aspect_ratio,
    )
    size = fields["size"]
    width, height = map(int, size.split("x"))
    ratio_w, ratio_h = map(int, aspect_ratio.split(":"))
    assert size == f"{width}x{height}"
    assert width * ratio_h == height * ratio_w
    assert 0 < width <= 3840 and 0 < height <= 3840
    assert width % 16 == height % 16 == 0
    assert 655_360 <= width * height <= 8_294_400
    assert max(width, height) <= 3 * min(width, height)

    if image_size != "1K":
        cap = 2048 if image_size == "2K" else 3840
        assert max(width, height) <= cap
        # One more 16-pixel unit of the reduced ratio must exceed a limit.
        divisor = gcd(ratio_w, ratio_h)
        next_w = width + 16 * (ratio_w // divisor)
        next_h = height + 16 * (ratio_h // divisor)
        assert max(next_w, next_h) > cap or next_w * next_h > 8_294_400

    if (image_size, aspect_ratio) in _PRESET_EXAMPLES:
        assert size == _PRESET_EXAMPLES[image_size, aspect_ratio]


@pytest.mark.parametrize(
    ("dimensions", "aspect_ratio"),
    [
        pytest.param((1024, 640), "8:5", id="minimum-area"),
        pytest.param((3840, 2160), "16:9", id="maximum-area-and-edge"),
        pytest.param((1280, 3840), "1:3", id="maximum-edge-and-aspect"),
        pytest.param((1792, 768), "7:3", id="reduced-ratio-not-a-preset-label"),
    ],
)
def test_openai_custom_dimensions_are_used_verbatim(edit_kwargs, dimensions, aspect_ratio):
    fields = _openai_wire_fields(
        edit_kwargs, image_size="custom", aspect_ratio=aspect_ratio, custom_dimensions=dimensions,
    )
    assert fields["size"] == f"{dimensions[0]}x{dimensions[1]}"


class _IntSubclass(int):
    pass


@pytest.mark.parametrize(
    ("image_size", "aspect_ratio", "dimensions"),
    [
        pytest.param("1k", "1:1", None, id="lowercase-tier"),
        pytest.param("8K", "1:1", None, id="unknown-tier"),
        pytest.param("1K", "auto", None, id="unknown-preset-ratio"),
        pytest.param("2K", "7:3", None, id="unlisted-equivalent-preset-ratio"),
        pytest.param("4K", "1:1", (2048, 2048), id="conflicting-preset-dimensions"),
        pytest.param("custom", "1:1", None, id="missing-dimensions"),
        pytest.param("custom", "1:1", [1024, 1024], id="not-a-tuple"),
        pytest.param("custom", "1:1", (1024,), id="missing-height"),
        pytest.param("custom", "1:1", (1024, 1024, 1024), id="extra-dimension"),
        pytest.param("custom", "1:1", (1024.0, 1024), id="float-width"),
        pytest.param("custom", "1:1", (1024, "1024"), id="string-height"),
        pytest.param("custom", "1:1", (_IntSubclass(1024), 1024), id="int-subclass-width"),
        pytest.param("custom", "1:1024", (True, 1024), id="bool-width"),
        pytest.param("custom", "0:1", (0, 1024), id="zero-width"),
        pytest.param("custom", "-1:1", (-1024, 1024), id="negative-width"),
        pytest.param("custom", "1025:1024", (1025, 1024), id="off-grid-width"),
        pytest.param("custom", "1024:1025", (1024, 1025), id="off-grid-height"),
        pytest.param("custom", "241:121", (3856, 1936), id="over-maximum-width"),
        pytest.param("custom", "121:241", (1936, 3856), id="over-maximum-height"),
        pytest.param("custom", "63:40", (1008, 640), id="below-minimum-area"),
        pytest.param("custom", "180:181", (2880, 2896), id="above-maximum-area"),
        pytest.param("custom", "97:32", (1552, 512), id="too-wide"),
        pytest.param("custom", "32:97", (512, 1552), id="too-tall"),
        pytest.param("custom", "21:9", (1792, 768), id="unreduced-custom-ratio"),
        pytest.param("custom", "16:9", (1536, 1024), id="mismatched-custom-ratio"),
    ],
)
def test_openai_builders_reject_invalid_geometry(edit_kwargs, image_size, aspect_ratio, dimensions):
    _assert_openai_builders_reject(
        edit_kwargs, image_size=image_size, aspect_ratio=aspect_ratio, custom_dimensions=dimensions,
    )


@pytest.mark.parametrize("model_id", _MODELS)
@pytest.mark.parametrize(
    ("quality", "complexity"),
    [("low", "high"), ("medium", "medium"), ("high", "low"), ("xhigh", "medium"), ("max", "low")],
)
def test_openai_sends_nondefault_quality_and_complexity(edit_kwargs, model_id, quality, complexity):
    fields = _openai_wire_fields(
        edit_kwargs,
        model_id=model_id,
        image_size="custom",
        aspect_ratio="97:65",
        custom_dimensions=(1552, 1040),
        quality=quality,
        complexity=complexity,
    )
    assert fields == {
        "model": model_id,
        "prompt": _PROMPT,
        "size": "1552x1040",
        "quality": quality,
        "complexity": complexity,
        "output_format": "png",
        "n": 1,
    }


@pytest.mark.parametrize(
    ("field", "value"),
    [("quality", "ultra"), ("quality", "AUTO"), ("quality", None),
     ("complexity", "auto"), ("complexity", "HIGH"), ("complexity", None)],
)
def test_openai_builders_reject_unknown_quality_or_complexity(edit_kwargs, field, value):
    _assert_openai_builders_reject(edit_kwargs, **{field: value})


@pytest.mark.parametrize(
    ("provider", "model_id", "image_size"),
    [
        ("openrouter", "google/gemini-3.1-flash-image", "1K"),
        ("openrouter", "google/gemini-3.1-flash-image", "4K"),
        ("aihubmix", "gemini-3.1-flash-image", "1K"),
        ("aihubmix", "gemini-nano-banana-2.1", "2K"),
    ],
)
def test_openai_quality_and_complexity_do_not_leak_to_other_providers(
    edit_kwargs, provider, model_id, image_size
):
    overrides = dict(provider=provider, model_id=model_id, image_size=image_size)
    options = dict(quality="max", complexity="low")
    generation = _generation(**overrides, **options)
    edit = ApiClient.build_edit_request(
        **(edit_kwargs | overrides | options), annotated_image=edit_kwargs["original_image"],
    )
    for request in (generation, edit):
        assert b'"quality"' not in request.body
        assert b'"complexity"' not in request.body


@pytest.mark.parametrize("operation", ["generations", "edits"])
def test_openai_only_accepts_the_fixed_operation_url(edit_kwargs, operation):
    def build(url: str) -> ApiRequest:
        if operation == "generations":
            return _generation(api_url=url)
        return ApiClient.build_edit_request(**edit_kwargs, api_url=url)

    expected, other = (_GENERATIONS, _EDITS) if operation == "generations" else (_EDITS, _GENERATIONS)
    assert build(expected).url == expected
    for wrong in (other, expected.replace("api.openai.com", "gateway.example.test"),
                  expected + "?target=elsewhere", ""):
        with pytest.raises(ApiClientError):
            build(wrong)


@pytest.mark.parametrize(
    ("model_id", "aspect_ratio", "size", "pass_guide"),
    [
        (_MODELS[0], "1:1", "1024x1024", False),
        (_MODELS[1], "3:2", "1536x1024", True),
        (_MODELS[0], "2:3", "1024x1536", False),
    ],
)
def test_openai_edits_send_only_original_and_pixel_aligned_rgba_mask(
    edit_kwargs, model_id, aspect_ratio, size, pass_guide
):
    guide = b"not an image: the OpenAI adapter must ignore the color guide"
    kwargs = edit_kwargs | dict(model_id=model_id, aspect_ratio=aspect_ratio)
    if pass_guide:
        kwargs.update(annotated_image=guide, annotation_color="magenta")
    request = ApiClient.build_edit_request(**kwargs)

    assert request.provider is Provider.OPENAI
    assert request.url == _EDITS
    assert request.headers["Authorization"] == f"Bearer {_KEY}"
    parts = _multipart_parts(request)
    fields = {
        "model": model_id,
        "prompt": _PROMPT,
        "size": size,
        "quality": "auto",
        "complexity": "high",
        "output_format": "png",
        "n": "1",
    }
    assert parts.keys() == fields.keys() | {"image", "mask"}
    assert _multipart_fields(parts) == fields

    original = QImage.fromData(kwargs["original_image"], "PNG")
    wire_original = QImage.fromData(_png_part(parts["image"]), "PNG")
    assert wire_original.size() == original.size()
    for y in range(original.height()):
        for x in range(original.width()):
            assert wire_original.pixelColor(x, y) == original.pixelColor(x, y), (x, y)
    _assert_alpha_mask(_png_part(parts["mask"]), (5, 3), _SELECTED)


def test_openai_jpeg_exif_is_applied_before_matching_the_selection(edit_kwargs):
    # The asymmetric quadrants distinguish a rotation from a resize or mirroring.
    image = Image.new("RGB", (31, 19), "red")
    image.paste("blue", (15, 0, 31, 9))
    image.paste("green", (0, 9, 15, 19))
    image.paste("yellow", (15, 9, 31, 19))
    exif = image.getexif()
    exif[274] = 6  # Rotate 90 degrees clockwise for display.
    stream = BytesIO()
    image.save(stream, "JPEG", quality=95, subsampling=0, exif=exif)
    original_jpeg = stream.getvalue()
    with Image.open(BytesIO(original_jpeg)) as stored:
        assert stored.size == (31, 19) and stored.getexif()[274] == 6
        upright = ImageOps.exif_transpose(stored)
    selected = {(18, 0), (3, 7), (13, 21), (0, 30)}
    kwargs = edit_kwargs | dict(
        original_image=original_jpeg,
        selection_mask=_selection_png(19, 31, selected),
    )
    parts = _multipart_parts(ApiClient.build_edit_request(**kwargs))

    with Image.open(BytesIO(_png_part(parts["image"]))) as wire:
        assert wire.size == upright.size == (19, 31)
        assert wire.getexif().get(274, 1) == 1
        rgb = wire.convert("RGB")
        for xy in ((4, 5), (14, 5), (4, 24), (14, 24)):
            actual, expected = rgb.getpixel(xy), upright.getpixel(xy)
            assert max(abs(a - b) for a, b in zip(actual, expected, strict=True)) <= 3
    _assert_alpha_mask(_png_part(parts["mask"]), (19, 31), selected)

    # A mask at the JPEG's stored (rather than displayed) size is not aligned.
    kwargs["selection_mask"] = _selection_png(31, 19, {(4, 6)})
    with pytest.raises(ApiClientError):
        ApiClient.build_edit_request(**kwargs)


@pytest.mark.parametrize(
    "defect", ["missing", "empty", "unselected", "non-png", "corrupt", "mismatched", "non-binary"],
)
def test_openai_edit_rejects_invalid_mask(edit_kwargs, defect):
    if defect == "missing":
        del edit_kwargs["selection_mask"]
    elif defect == "non-binary":
        mask = QImage.fromData(edit_kwargs["selection_mask"], "PNG")
        mask.setPixelColor(1, 0, QColor(128, 128, 128))
        edit_kwargs["selection_mask"] = _encode(mask)
    else:
        edit_kwargs["selection_mask"] = {
            "empty": b"",
            "unselected": _selection_png(5, 3, set()),
            "non-png": _encode(_source_image(), "BMP"),
            "corrupt": _PNG_SIGNATURE + b"not a PNG image",
            "mismatched": _selection_png(3, 5, {(0, 1)}),
        }[defect]
    with pytest.raises(ApiClientError):
        ApiClient.build_edit_request(**edit_kwargs)


@pytest.mark.parametrize("image_arg", ["original_image", "selection_mask"])
def test_openai_edit_rejects_invalid_png_dimensions(edit_kwargs, image_arg):
    png = bytearray(edit_kwargs[image_arg])
    assert png[12:16] == b"IHDR"
    png[16:20] = (0).to_bytes(4, "big")  # Width zero, with a correctly checksummed header.
    png[29:33] = zlib.crc32(png[12:29]).to_bytes(4, "big")
    edit_kwargs[image_arg] = bytes(png)
    with pytest.raises(ApiClientError):
        ApiClient.build_edit_request(**edit_kwargs)


@pytest.mark.parametrize(
    ("part_name", "constant", "official_limit"),
    [("image", "OPENAI_SOURCE_MAX_BYTES", 50_000_000), ("mask", "OPENAI_MASK_MAX_BYTES", 4_000_000)],
)
def test_openai_edit_byte_caps_are_strict_and_apply_to_encoded_png(
    edit_kwargs, monkeypatch, part_name, constant, official_limit
):
    assert getattr(api_client, constant) == official_limit
    if part_name == "image":
        # A small, lossy JPEG whose decoded pixels need more space in PNG.
        width, height = 64, 32
        pixels = random.Random(27).randbytes(width * height * 3)
        source = QImage(pixels, width, height, width * 3, QImage.Format.Format_RGB888)
        edit_kwargs["original_image"] = _encode(source, "JPEG", quality=60)
        edit_kwargs["selection_mask"] = _selection_png(width, height, {(7, 13)})
        input_size = len(edit_kwargs["original_image"])
    else:
        # The gray PNG needs more space once converted to RGBA.
        input_size = len(edit_kwargs["selection_mask"])
    parts = _multipart_parts(ApiClient.build_edit_request(**edit_kwargs))
    encoded_size = len(_png_part(parts[part_name]))
    assert input_size < encoded_size

    monkeypatch.setattr(api_client, constant, encoded_size + 1)
    below_cap = _multipart_parts(ApiClient.build_edit_request(**edit_kwargs))
    assert len(_png_part(below_cap[part_name])) == encoded_size
    monkeypatch.setattr(api_client, constant, encoded_size)
    with pytest.raises(ApiClientError):
        ApiClient.build_edit_request(**edit_kwargs)


def _b64(raw: bytes) -> str:
    return base64.b64encode(raw).decode("ascii")


def _parse(body: bytes | str, **limits: int) -> ApiResult:
    return ApiClient.parse_response(provider="openai", body=body, status_code=200, **limits)


@pytest.mark.parametrize(
    ("usage", "expected"),
    [
        (None, (0, 0)),
        ({"input_tokens": 17, "output_tokens": 29, "total_tokens": 46}, (17, 29)),
        ({"output_tokens": 5}, (0, 5)),
        ({"input_tokens": True, "output_tokens": -1}, (0, 0)),
        ({"input_tokens": "bad", "output_tokens": None}, (0, 0)),
    ],
)
def test_openai_parses_png_and_optional_usage(usage, expected):
    raw = _encode(_source_image())
    document = {"data": [{"b64_json": _b64(raw)}]}
    if usage is not None:
        document["usage"] = usage

    result = _parse(json.dumps(document))

    assert result.image is not None
    assert result.image.data == raw and result.image.mime_type == "image/png"
    assert (result.image.width, result.image.height) == (5, 3)
    assert result.remote_image_url is None and result.text == ""
    assert (result.input_tokens, result.output_tokens) == expected
    assert type(result.input_tokens) is type(result.output_tokens) is int


def test_openai_parser_honors_response_byte_and_image_pixel_limits():
    body = json.dumps({"data": [{"b64_json": _b64(_encode(_source_image()))}]}).encode("utf-8")
    assert _parse(body, max_response_bytes=len(body), max_image_pixels=15).image is not None
    with pytest.raises(ApiClientError):
        _parse(body, max_response_bytes=len(body) - 1)
    with pytest.raises(ApiClientError):
        _parse(body, max_image_pixels=14)


def test_openai_parser_accepts_high_entropy_4k_rgba_with_bounded_headroom():
    width, height = 3840, 2160
    pixel_bytes = 4 * width * height
    # Deterministic random RGBA exercises a large response; a solid-color 4K PNG
    # would barely test the byte limit. Borrow the pixel buffer and encode once.
    with BytesIO() as stream, Image.frombuffer(
        "RGBA", (width, height), random.Random(27).randbytes(pixel_bytes), "raw", "RGBA", 0, 1,
    ) as image:
        image.save(stream, "PNG", compress_level=1)
        png = stream.getvalue()
    del image  # Release the borrowed pixel buffer before creating the JSON body.
    assert png[25] == 6  # RGBA, not RGB or an indexed palette.
    assert len(png) > pixel_bytes * 99 // 100
    digest = sha256(png).digest()
    body = b"".join((b'{"data":[{"b64_json":"', base64.b64encode(png), b'"}]}'))
    del png  # Do not retain a second PNG while the parser decodes the body.

    mib = 1024**2
    assert len(body) + 16 * mib <= MAX_RESPONSE_BYTES <= 64 * mib
    result = _parse(body)
    assert result.image is not None and result.image.mime_type == "image/png"
    assert (result.image.width, result.image.height) == (width, height)
    assert sha256(result.image.data).digest() == digest


@pytest.mark.parametrize(
    "kind",
    ["url-only", "second-item", "sse", "wrapped-array", "chat", "gemini", "media-task",
     "whitespace", "data-uri", "bad-base64", "corrupt-png", "non-png"],
)
def test_openai_parser_rejects_non_png_or_noncanonical_envelopes(kind):
    encoded = _b64(_encode(_source_image()))
    item = {"b64_json": encoded}
    document = {"data": [item]}
    uri = "data:image/png;base64," + encoded
    alternate = {
        "url-only": {"data": [{"url": "https://cdn.example.test/file.png"}]},
        "second-item": {"data": [{}, item]},
        "wrapped-array": [document],
        "chat": {"choices": [{"message": {"images": [{"image_url": {"url": uri}}]}}]},
        "gemini": {"candidates": [{"content": {"parts": [{"inlineData": {"data": encoded, "mimeType": "image/png"}}]}}]},
        "media-task": {"object": "image", "status": "completed", "output": [item]},
    }
    invalid_base64_or_image = {
        "whitespace": encoded[:8] + "\n" + encoded[8:],
        "data-uri": uri,
        "bad-base64": "%not-base64%",
        "corrupt-png": _b64(_PNG_SIGNATURE + b"not an image"),
        "non-png": _b64(_encode(_source_image(), "BMP")),
    }
    if kind == "sse":
        body = f"event: message\ndata: {json.dumps(document)}\n\ndata: [DONE]\n\n"
    elif kind in alternate:
        body = json.dumps(alternate[kind])
    else:
        body = json.dumps({"data": [{"b64_json": invalid_base64_or_image[kind]}]})
    with pytest.raises(ApiClientError):
        _parse(body)


def test_openai_parser_rejects_http_error_even_with_image_payload():
    body = json.dumps({"data": [{"b64_json": _b64(_encode(_source_image()))}]})
    with pytest.raises(ApiProtocolError, match="HTTP 429"):
        ApiClient.parse_response(provider=Provider.OPENAI, body=body, status_code=429)
