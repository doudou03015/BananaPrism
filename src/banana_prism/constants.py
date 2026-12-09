"""Application-wide constants and immutable product configuration."""

from __future__ import annotations

from dataclasses import dataclass
from math import gcd, isqrt
from typing import TypeGuard


APP_ID = "BananaPrism"
APP_DISPLAY_NAME = "BananaPrism"
LEGACY_APP_ID = "NanaBananaStudio"
SETTINGS_SCHEMA_VERSION = 1
SECRET_SCHEMA_VERSION = 1


@dataclass(frozen=True, slots=True)
class ProviderSpec:
    provider_id: str
    label: str
    api_url: str
    key_url: str


SIZES = ("1K", "2K", "4K")
OPENROUTER_IMAGES_URL = "https://openrouter.ai/api/v1/images"
AIHUBMIX_IMAGES_URL = "https://aihubmix.com/ai/v1/images/generations"
AIHUBMIX_TASK_SETTINGS_URL = "https://console.aihubmix.com/async-tasks"
OPENAI_GENERATIONS_URL = "https://api.openai.com/v1/images/generations"
OPENAI_EDITS_URL = "https://api.openai.com/v1/images/edits"
OPENAI_STANDARD_SIZE = "1K"
OPENAI_CUSTOM_SIZE = "custom"
OPENAI_SIZES = (OPENAI_STANDARD_SIZE, "2K", "4K", OPENAI_CUSTOM_SIZE)
OPENAI_QUALITIES = ("auto", "low", "medium", "high", "xhigh", "max")
OPENAI_COMPLEXITIES = ("low", "medium", "high")
DEFAULT_OPENAI_QUALITY = "auto"
DEFAULT_OPENAI_COMPLEXITY = "high"
DEFAULT_OPENAI_CUSTOM_DIMENSIONS = (1536, 1024)
OPENAI_EDGE_STEP = 16
OPENAI_MAX_EDGE = 3840
OPENAI_MAX_ASPECT_RATIO = 3
OPENAI_MIN_PIXELS = 655_360
OPENAI_MAX_PIXELS = 8_294_400
# Conservative app-side caps for masked editing; the SDK specifies <4 MB for masks.
OPENAI_SOURCE_MAX_BYTES = 50_000_000
OPENAI_MASK_MAX_BYTES = 4_000_000
OPENAI_PROMPT_MAX_CHARS = 32_000


@dataclass(frozen=True, slots=True)
class ModelSpec:
    # Preferences and queued tasks use this key, not a menu index or provider ID.
    key: str
    label_key: str
    short_name: str
    google_release_date: str
    aihubmix_release_date: str
    openrouter_release_date: str
    aihubmix_media: bool
    supported_sizes: tuple[str, ...] = SIZES
    openai_release_date: str | None = None

    def supports_provider(self, provider: str) -> bool:
        if self.openai_release_date is not None:
            return provider == "openai"
        return provider in {"openrouter", "aihubmix"}

    def wire_id(self, provider: str) -> str:
        if not self.supports_provider(provider):
            raise ValueError(f"Unsupported model provider: {provider!r}")
        return f"google/{self.key}" if provider == "openrouter" else self.key

    def platform_release_date(self, provider: str) -> str:
        if provider == "openai" and self.openai_release_date is not None:
            return self.openai_release_date
        if self.supports_provider(provider):
            return self.aihubmix_release_date if provider == "aihubmix" else self.openrouter_release_date
        raise ValueError(f"Unsupported model provider: {provider!r}")


@dataclass(frozen=True, slots=True)
class AnnotationColorSpec:
    """One consistently rendered and described edit-guide colour."""

    color_id: str
    label_key: str
    fill_rgba: tuple[int, int, int, int]
    border_rgba: tuple[int, int, int, int]


API_PROVIDERS: dict[str, ProviderSpec] = {
    "openrouter": ProviderSpec(
        provider_id="openrouter",
        label="OpenRouter",
        api_url="https://openrouter.ai/api/v1/chat/completions",
        key_url="https://openrouter.ai/settings/keys",
    ),
    "aihubmix": ProviderSpec(
        provider_id="aihubmix",
        label="AiHubMix",
        api_url="https://aihubmix.com/gemini/v1beta/models/{model}:streamGenerateContent",
        key_url="https://aihubmix.com/user/token",
    ),
    "openai": ProviderSpec(
        provider_id="openai",
        label="OpenAI",
        api_url=OPENAI_GENERATIONS_URL,
        key_url="https://platform.openai.com/api-keys",
    ),
}

# Stable Gemini releases for OpenRouter and AiHubMix.
MODELS: tuple[ModelSpec, ...] = (
    ModelSpec(
        key="gemini-nano-banana-3",
        label_key="model.nano_banana_3",
        short_name="NanoBanana3",
        google_release_date="2026-12-08",
        aihubmix_release_date="2026-12-09",
        openrouter_release_date="2026-12-08",
        aihubmix_media=True,
    ),
    ModelSpec(
        key="gemini-nano-banana-2.1",
        label_key="model.nano_banana_21",
        short_name="NanoBanana2.1",
        google_release_date="2026-10-06",
        aihubmix_release_date="2026-10-07",
        openrouter_release_date="2026-10-06",
        aihubmix_media=True,
    ),
    ModelSpec(
        key="gemini-3.1-flash-image",
        label_key="model.gemini_31_flash",
        short_name="NanoBanana2",  # Preserve the filename stem for the retained model.
        google_release_date="2026-05-28",
        aihubmix_release_date="2026-05-28",
        openrouter_release_date="2026-06-18",
        aihubmix_media=False,
    ),
)
OPENAI_MODELS: tuple[ModelSpec, ...] = (
    ModelSpec(
        key="gpt-image-2.6-flare",
        label_key="model.gpt_image_flare",
        short_name="GPT-Image-2.6-Flare",
        google_release_date="",
        aihubmix_release_date="",
        openrouter_release_date="",
        aihubmix_media=False,
        supported_sizes=OPENAI_SIZES,
        openai_release_date="2026-11-04",
    ),
    ModelSpec(
        key="gpt-image-2.6-sunburst",
        label_key="model.gpt_image_sunburst",
        short_name="GPT-Image-2.6-Sunburst",
        google_release_date="",
        aihubmix_release_date="",
        openrouter_release_date="",
        aihubmix_media=False,
        supported_sizes=OPENAI_SIZES,
        openai_release_date="2026-11-04",
    ),
)
MODEL_BY_KEY = {model.key: model for model in (*MODELS, *OPENAI_MODELS)}
DEFAULT_MODEL_KEY = "gemini-3.1-flash-image"
DEFAULT_OPENAI_MODEL_KEY = OPENAI_MODELS[0].key


def models_for_provider(provider: str | None) -> tuple[ModelSpec, ...]:
    if provider == "openai":
        return OPENAI_MODELS
    if provider in (None, "openrouter", "aihubmix"):
        return MODELS
    return ()


def resolve_wire_model(provider: str, model_id: str) -> ModelSpec | None:
    """Reject retired, preview and other providers' IDs rather than substituting a model."""
    if provider not in ("openrouter", "aihubmix", "openai"):
        return None
    return next(
        (model for model in models_for_provider(provider) if model.wire_id(provider) == model_id),
        None,
    )


RATIOS = ("16:9", "1:1", "4:3", "3:2", "9:16", "3:4")
DEFAULT_RATIO = "1:1"
SIZE_DIMENSIONS: dict[str, dict[str, tuple[int, int]]] = {
    "1K": {
        "16:9": (1376, 768), "9:16": (768, 1376), "1:1": (1024, 1024),
        "4:3": (1184, 888), "3:2": (1248, 832), "3:4": (888, 1184),
    },
    "2K": {
        "16:9": (2752, 1536), "9:16": (1536, 2752), "1:1": (2048, 2048),
        "4:3": (2368, 1776), "3:2": (2496, 1664), "3:4": (1776, 2368),
    },
    "4K": {
        "16:9": (5504, 3072), "9:16": (3072, 5504), "1:1": (4096, 4096),
        "4:3": (4736, 3552), "3:2": (4992, 3328), "3:4": (3552, 4736),
    },
}

# GPT Image 2.6 still-image presets. Keep the three recommended 1K sizes
# unchanged; the other presets are derived from the documented custom-size rules.
# These are application tiers, not API enum values.
_OPENAI_1K_DIMENSIONS = {
    "1:1": (1024, 1024),
    "3:2": (1536, 1024),
    "2:3": (1024, 1536),
    "16:9": (1536, 864),
    "9:16": (864, 1536),
    "4:3": (1536, 1152),
    "3:4": (1152, 1536),
    "5:4": (1280, 1024),
    "4:5": (1024, 1280),
    "2:1": (1536, 768),
    "1:2": (768, 1536),
    "21:9": (1792, 768),
    "9:21": (768, 1792),
    "3:1": (1536, 512),
    "1:3": (512, 1536),
}
OPENAI_RATIOS = tuple(_OPENAI_1K_DIMENSIONS)


def is_openai_size_valid(dimensions: object) -> TypeGuard[tuple[int, int]]:
    if not isinstance(dimensions, tuple) or len(dimensions) != 2:
        return False
    width, height = dimensions
    if any(type(edge) is not int or not 0 < edge <= OPENAI_MAX_EDGE
           or edge % OPENAI_EDGE_STEP for edge in dimensions):
        return False
    return (
        max(width, height) <= OPENAI_MAX_ASPECT_RATIO * min(width, height)
        and OPENAI_MIN_PIXELS <= width * height <= OPENAI_MAX_PIXELS
    )


def reduced_aspect_ratio(dimensions: tuple[int, int]) -> str:
    width, height = dimensions
    divisor = gcd(width, height)
    return f"{width // divisor}:{height // divisor}"


def output_dimensions(
    provider: str | None,
    size: str,
    ratio: str,
    *,
    custom_dimensions: tuple[int, int] | None = None,
) -> tuple[int, int] | None:
    if not isinstance(size, str) or not isinstance(ratio, str):
        return None
    if provider != "openai":
        return SIZE_DIMENSIONS.get(size, {}).get(ratio) if custom_dimensions is None else None
    if size == OPENAI_CUSTOM_SIZE:
        if is_openai_size_valid(custom_dimensions) and ratio == reduced_aspect_ratio(custom_dimensions):
            return custom_dimensions
        return None
    base = _OPENAI_1K_DIMENSIONS.get(ratio)
    if base is None or custom_dimensions is not None or size not in OPENAI_SIZES:
        return None
    if size == OPENAI_STANDARD_SIZE:
        return base
    w, h = (int(part) for part in reduced_aspect_ratio(base).split(":"))
    unit_width, unit_height = OPENAI_EDGE_STEP * w, OPENAI_EDGE_STEP * h
    edge = 2048 if size == "2K" else OPENAI_MAX_EDGE
    # Use the largest whole scale that preserves the exact aspect ratio and
    # satisfies both the selected edge budget and OpenAI's total pixel cap.
    scale = min(edge // max(unit_width, unit_height),
                isqrt(OPENAI_MAX_PIXELS // (unit_width * unit_height)))
    return unit_width * scale, unit_height * scale


REQUEST_TIMEOUT_MS = 300_000
REMOTE_IMAGE_TIMEOUT_MS = 120_000
MAX_RESPONSE_BYTES = 64 * 1024 * 1024
MAX_IMAGE_PIXELS = 64_000_000
PROMPT_SAVE_LENGTH_DEFAULT = 30
MAX_FILENAME_LENGTH = 220
DEFAULT_BRUSH_RADIUS = 30
MAX_UNDO_COMMANDS = 30
ZOOM_MIN = 0.05
ZOOM_MAX = 10.0
ZOOM_STEP = 0.15
DEFAULT_ANNOTATION_COLOR = "red"
ANNOTATION_COLORS: dict[str, AnnotationColorSpec] = {
    "red": AnnotationColorSpec(
        "red", "main.annotation.color.red", (255, 45, 45, 150), (255, 78, 78, 255)
    ),
    "green": AnnotationColorSpec(
        "green", "main.annotation.color.green", (0, 225, 105, 150), (55, 255, 145, 255)
    ),
    "magenta": AnnotationColorSpec(
        "magenta", "main.annotation.color.magenta", (255, 0, 205, 150), (255, 80, 225, 255)
    ),
    "cyan": AnnotationColorSpec(
        "cyan", "main.annotation.color.cyan", (0, 205, 255, 150), (75, 225, 255, 255)
    ),
    "yellow": AnnotationColorSpec(
        "yellow", "main.annotation.color.yellow", (245, 213, 71, 140), (255, 230, 90, 255)
    ),
}
# Compatibility aliases for code that has not selected a colour explicitly.
ANNOTATION_COLOR = ANNOTATION_COLORS[DEFAULT_ANNOTATION_COLOR].fill_rgba
ANNOTATION_BORDER_COLOR = ANNOTATION_COLORS[DEFAULT_ANNOTATION_COLOR].border_rgba
OUTPUT_DPI = 300.0
