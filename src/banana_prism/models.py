"""Pure data contracts shared by services and UI."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum

from banana_prism.constants import DEFAULT_OPENAI_COMPLEXITY, DEFAULT_OPENAI_QUALITY


class JobState(str, Enum):
    IDLE = "idle"
    RUNNING = "running"
    CANCELLING = "cancelling"


class QueueStatus(str, Enum):
    PENDING = "pending"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"
    CANCELLED = "cancelled"


@dataclass(slots=True)
class TokenUsage:
    input_tokens: int = 0
    output_tokens: int = 0


@dataclass(slots=True)
class GenerationRequest:
    prompt: str
    model_id: str
    model_short_name: str
    size: str
    ratio: str
    preset_id: str
    provider: str
    requested_output_format: str = "png"
    requested_dpi: float = 300.0
    openai_quality: str = DEFAULT_OPENAI_QUALITY
    openai_complexity: str = DEFAULT_OPENAI_COMPLEXITY
    custom_dimensions: tuple[int, int] | None = None


@dataclass(slots=True)
class GenerationResult:
    image_bytes: bytes
    fmt: str
    width: int
    height: int
    request: GenerationRequest
    text_content: str = ""
    usage: TokenUsage | None = None
    timestamp: datetime = field(default_factory=datetime.now)
    saved_path: str | None = None
    output_dpi: tuple[float, float] | None = None


@dataclass(slots=True)
class EditRequest:
    source_image_bytes: bytes
    annotated_image_bytes: bytes
    edit_prompt: str
    model_id: str
    model_short_name: str
    size: str
    ratio: str
    preset_id: str
    provider: str
    source_fmt: str = "png"
    source_dpi: tuple[float, float] | None = None
    wire_source_fmt: str | None = None
    selection_mask_bytes: bytes = b""
    annotation_color: str = "red"
    requested_output_format: str = "png"
    requested_dpi: float = 300.0
    openai_quality: str = DEFAULT_OPENAI_QUALITY
    openai_complexity: str = DEFAULT_OPENAI_COMPLEXITY
    custom_dimensions: tuple[int, int] | None = None

    @property
    def uploads_selection_mask(self) -> bool:
        return self.provider == "openai"

    @property
    def wire_reference_count(self) -> int:
        # The separately transmitted mask is not a reference image.
        return 1 if self.uploads_selection_mask else 2

    @property
    def uploaded_source_format(self) -> str:
        return "png" if self.uploads_selection_mask else self.wire_source_fmt or self.source_fmt


@dataclass(slots=True)
class EditResult:
    image_bytes: bytes
    fmt: str
    width: int
    height: int
    request: EditRequest
    text_content: str = ""
    usage: TokenUsage | None = None
    timestamp: datetime = field(default_factory=datetime.now)
    saved_path: str | None = None
    output_dpi: tuple[float, float] | None = None


@dataclass(slots=True)
class QueuedTask:
    prompt: str
    preset_id: str
    model_key: str
    size_index: int | None
    ratio: str
    output_format: str = "png"
    output_dpi: float = 300.0
    status: QueueStatus = QueueStatus.PENDING
    error_message: str = ""
    # Keep Gemini's existing index; OpenAI snapshots use a stable tier key.
    openai_size: str | None = None
    openai_quality: str = DEFAULT_OPENAI_QUALITY
    openai_complexity: str = DEFAULT_OPENAI_COMPLEXITY
    custom_dimensions: tuple[int, int] | None = None


@dataclass(frozen=True, slots=True)
class ApiPreset:
    preset_id: str
    name: str
    provider: str
    credential_ref: str
