from __future__ import annotations

import tomllib
from pathlib import Path

from PIL import Image

from banana_prism import __version__
from banana_prism.constants import (
    DEFAULT_MODEL_KEY, MODEL_BY_KEY, MODELS, RATIOS, SIZES, SIZE_DIMENSIONS,
    resolve_wire_model,
)
from banana_prism.i18n import tr


ROOT = Path(__file__).resolve().parents[1]


def test_runtime_version_comes_from_project_metadata():
    with (ROOT / "pyproject.toml").open("rb") as stream:
        expected = tomllib.load(stream)["project"]["version"]
    assert __version__ == expected


def test_frozen_spec_bundles_the_version_source():
    spec = (ROOT / "BananaPrism.spec").read_text(encoding="utf-8")
    assert 'root / "pyproject.toml"' in spec
    verifier = (ROOT / "scripts" / "verify_package.py").read_text(encoding="utf-8")
    assert 'BANANAPRISM_DATA_DIR' in verifier
    assert '"--smoke-test"' in verifier


def test_only_requested_stable_models_and_platform_dates_are_offered():
    assert [
        (tr(model.label_key), model.key, model.google_release_date,
         model.platform_release_date("aihubmix"), model.platform_release_date("openrouter"))
        for model in MODELS
    ] == [
        ("Gemini Nano Banana 3", "gemini-nano-banana-3", "2026-12-08", "2026-12-09", "2026-12-08"),
        ("Gemini Nano Banana 2.1", "gemini-nano-banana-2.1", "2026-10-06", "2026-10-07", "2026-10-06"),
        ("Gemini 3.1 Flash Image", "gemini-3.1-flash-image", "2026-05-28", "2026-05-28", "2026-06-18"),
    ]
    assert MODEL_BY_KEY[DEFAULT_MODEL_KEY].key == "gemini-3.1-flash-image"
    for model in MODELS:
        assert model.supported_sizes == SIZES
        assert model.wire_id("openrouter") == f"google/{model.key}"
        assert model.wire_id("aihubmix") == model.key
        for provider in ("aihubmix", "openrouter"):
            assert resolve_wire_model(provider, model.wire_id(provider)) is model
        assert resolve_wire_model("aihubmix", model.wire_id("openrouter")) is None
        assert resolve_wire_model("openrouter", model.wire_id("aihubmix")) is None
    assert resolve_wire_model("aihubmix", "gemini-3.1-flash-image-preview") is None
    assert resolve_wire_model("openrouter", "google/gemini-3-pro-image") is None


def test_all_size_ratio_combinations_have_dimensions():
    assert tuple(SIZE_DIMENSIONS) == SIZES
    for size in SIZES:
        assert set(SIZE_DIMENSIONS[size]) == set(RATIOS)
        assert all(width > 0 and height > 0 for width, height in SIZE_DIMENSIONS[size].values())


def test_windows_icon_contains_expected_resolutions():
    with Image.open(ROOT / "resources" / "banana_prism.ico") as icon:
        assert icon.ico.sizes() == {
            (16, 16), (24, 24), (32, 32), (48, 48),
            (64, 64), (128, 128), (256, 256),
        }
