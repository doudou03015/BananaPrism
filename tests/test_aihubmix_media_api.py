"""Offline fixtures for the two models' published AiHubMix image schemas."""
from __future__ import annotations

import base64
import json

import pytest
from PySide6.QtCore import QByteArray, QBuffer, QIODevice
from PySide6.QtGui import QColor, QImage

from banana_prism.services.api_client import (
    ApiClient,
    ApiClientError,
    ApiProtocolError,
    ImageValidationError,
    UnsafeImageUrlError,
)


MEDIA_IDS = ("gemini-nano-banana-3", "gemini-nano-banana-2.1")
MEDIA_URL = "https://aihubmix.com/ai/v1/images/generations"
CONTENT_URL = "https://aihubmix.com/ai/v1/images/task_a/content/result_b"


def image(color: str) -> bytes:
    value = QImage(8, 6, QImage.Format.Format_RGB32)
    value.fill(QColor(color))
    target = QByteArray()
    buffer = QBuffer(target)
    assert buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    assert value.save(buffer, "PNG")
    return bytes(target)


@pytest.mark.parametrize("model_id", MEDIA_IDS)
@pytest.mark.parametrize("size", ["1K", "2K", "4K"])
@pytest.mark.parametrize("edit", [False, True], ids=["generate", "edit"])
def test_aihubmix_media_request_matches_model_specific_schema(model_id, size, edit):
    common = dict(provider="aihubmix", api_key="unit-test-key", model_id=model_id,
                  aspect_ratio="4:3", image_size=size, api_url=None)
    if edit:
        request = ApiClient.build_edit_request(
            **common, edit_prompt="test", original_image=image("black"),
            annotated_image=image("yellow"), annotation_color="yellow",
            selection_mask=image("white"),
        )
    else:
        request = ApiClient.build_generation_request(**common, prompt="test")
    assert request.url == MEDIA_URL and request.aihubmix_media
    assert request.headers == {"Content-Type": "application/json", "Authorization": "Bearer unit-test-key"}
    payload = json.loads(request.body)
    if edit:
        # Original before guide, each decodable JPEG at the same source scale;
        # the local selection mask is not a third input or an extra field.
        references = payload.pop("images")
        assert len(references) == 2
        for uri, color in zip(references, ("black", "yellow"), strict=True):
            header, encoded = uri.split(",", 1)
            assert header == "data:image/jpeg;base64"
            result = QImage.fromData(base64.b64decode(encoded, validate=True))
            assert (result.width(), result.height()) == (8, 6)
            assert abs(result.pixelColor(1, 1).red() - QColor(color).red()) <= 2
        prompt = payload.pop("prompt")
        assert "IMAGE 1 — ORIGINAL" in prompt and "banana-yellow" in prompt and "test" in prompt
    else:
        assert payload.pop("prompt") == "test"
    assert payload == {"model": model_id, "n": 1, "aspect_ratio": "4:3", "resolution": size}


@pytest.mark.parametrize("model", [*MEDIA_IDS, "gemini-3.1-flash-image"])
@pytest.mark.parametrize("size", ["1K", "2K", "4K"])
def test_openrouter_keeps_model_and_size_for_all_supported_models(model, size):
    model_id = "google/" + model
    request = ApiClient.build_generation_request(provider="openrouter", model_id=model_id,
        prompt="test", image_size=size, aspect_ratio="4:3", api_key="unit-test-key")
    assert request.payload["model"] == model_id and not request.aihubmix_media
    if size == "4K":
        assert request.url == "https://openrouter.ai/api/v1/images"
        assert request.payload["resolution"] == size
    else:
        assert request.url == "https://openrouter.ai/api/v1/chat/completions"
        assert request.payload["image_config"]["image_size"] == size


@pytest.mark.parametrize("provider,model_id,size", [
    ("openrouter", "gemini-nano-banana-3", "1K"),
    ("aihubmix", "google/gemini-nano-banana-3", "1K"),
    ("aihubmix", "google/gemini-3.1-flash-image", "1K"),
    ("aihubmix", "gemini-nano-banana-2.1-preview", "1K"),
    ("openrouter", "google/gemini-nano-banana-2.1 ", "1K"),
    ("openrouter", "google/gemini-3-pro-image", "1K"),
    ("aihubmix", "gemini-nano-banana-3", "8K"),
])
def test_reject_unsupported_wire_ids_and_size_before_delivery(provider, model_id, size):
    with pytest.raises(ApiClientError, match="Unsupported"):
        ApiClient.build_generation_request(provider=provider, model_id=model_id,
            prompt="test", image_size=size, aspect_ratio="4:3", api_key="unit-test-key")


def parse_task(task, **kwargs):
    return ApiClient.parse_response(provider="aihubmix", aihubmix_media=True,
                                    body=json.dumps(task), status_code=200, **kwargs)


def test_completed_task_prefers_valid_inline_result_with_full_image_validation():
    data = image("green")
    task = {"id": "task_a", "status": "completed", "output": [{
        "index": 0, "type": "file", "content_url": CONTENT_URL,
        "b64_json": base64.b64encode(data).decode(), "content_type": "image/png",
    }]}
    result = parse_task(task)
    assert result.image and result.image.data == data and result.remote_image_url is None
    with pytest.raises(ImageValidationError, match="pixel limit"):
        parse_task(task, max_image_pixels=1)
    with pytest.raises(ApiProtocolError, match="size limit"):
        parse_task(task, max_response_bytes=32)
    task["output"][0]["content_type"] = "image/jpeg"
    with pytest.raises(ImageValidationError, match="does not match"):
        parse_task(task)
    task["output"][0]["b64_json"] = "not an image"
    with pytest.raises(ImageValidationError):
        parse_task(task)


@pytest.mark.parametrize("status", ["pending", "in_progress", "failed", "cancelled", "unexpected", None])
def test_non_completed_sync_task_never_uses_output_or_falls_back_to_text(status):
    task = {"status": status, "output": [{"content_url": CONTENT_URL}],
            "choices": [{"message": {"content": "not an image"}}]}
    if status == "failed":
        task["error"] = {"code": "upstream_error", "message": "model failed"}
    with pytest.raises(ApiProtocolError, match="model failed" if status == "failed" else "did not complete"):
        parse_task(task)


@pytest.mark.parametrize("outputs", [[], {}, None, [{"url": CONTENT_URL}], [{"type": "text"}]])
def test_completed_task_requires_documented_result_fields(outputs):
    with pytest.raises(ApiProtocolError, match="output"):
        parse_task({"status": "completed", "output": outputs})


def test_content_result_uses_reported_https_url_without_synthesizing_or_following_it():
    result = parse_task({"status": "completed", "id": "task_a", "output": [
        {"type": "file", "b64_json": None, "content_url": CONTENT_URL}]})
    assert result.image is None and result.remote_image_url == CONTENT_URL
    assert result.aihubmix_task_id == "task_a"
    with pytest.raises(UnsafeImageUrlError):
        parse_task({"status": "completed", "output": [{"content_url": "http://example.test/image"}]})
