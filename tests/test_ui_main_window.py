from __future__ import annotations

import json
import os
from pathlib import Path
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PIL import Image as PILImage
from PySide6.QtCore import QByteArray, QBuffer, QIODevice, QObject, QPoint, Signal
from PySide6.QtGui import QColor, QCloseEvent, QDesktopServices, QImage, QImageReader
from PySide6.QtWidgets import QApplication, QDialog, QFrame, QMessageBox, QScrollArea

from banana_prism.constants import (
    DEFAULT_MODEL_KEY,
    DEFAULT_OPENAI_MODEL_KEY,
    MODELS,
    OPENAI_COMPLEXITIES,
    OPENAI_CUSTOM_SIZE,
    OPENAI_MODELS,
    OPENAI_PROMPT_MAX_CHARS,
    OPENAI_QUALITIES,
    OPENAI_RATIOS,
    OPENAI_SIZES,
    RATIOS,
    SIZES,
)
from banana_prism.i18n import tr
from banana_prism import __version__
from banana_prism.models import (
    ApiPreset,
    GenerationRequest,
    GenerationResult,
    QueueStatus,
)
from banana_prism.services.file_service import FileService
from banana_prism.services.log_service import REDACTION, register_process_secret
from banana_prism.ui.main_window import MainWindow


@pytest.fixture(scope="module")
def app() -> QApplication:
    return QApplication.instance() or QApplication([])


def png_bytes(width: int = 32, height: int = 24) -> bytes:
    image = QImage(width, height, QImage.Format.Format_ARGB32)
    image.fill(QColor("#284b78"))
    data = QByteArray()
    buffer = QBuffer(data)
    assert buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    assert image.save(buffer, "PNG")
    return bytes(data)


def image_bytes(fmt: str, width: int = 32, height: int = 24) -> bytes:
    image = QImage(width, height, QImage.Format.Format_RGB32)
    image.fill(QColor("#284b78"))
    data = QByteArray()
    buffer = QBuffer(data)
    assert buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    assert image.save(buffer, fmt.upper(), 95 if fmt.lower() in {"jpg", "jpeg"} else -1)
    return bytes(data)


class FakeSettings:
    def __init__(self) -> None:
        self.values = {
            "active_preset_id": "p1",
            "last_model_key": DEFAULT_MODEL_KEY,
            "last_size_index": 0,
            "last_ratio": "1:1",
            "last_output_format": "png",
            "last_output_dpi": 300,
            "last_annotation_color": "red",
            "confirm_requests": True,
            "today_gen": {"count": 0},
        }
        self.presets = (
            ApiPreset("p1", "Preset One", "openrouter", "api:p1"),
            ApiPreset("p2", "Preset Two", "aihubmix", "api:p2"),
        )
        self.keys = {"p1": "key-one", "p2": "key-two"}
        self.today_generation_count = 0

    def get(self, key: str, default=None):
        return self.values.get(key, default)

    def set(self, key: str, value) -> None:
        self.values[key] = value

    def get_api_key(self, preset_id: str) -> str | None:
        return self.keys.get(preset_id)

    def increment_generation_count(self) -> int:
        self.today_generation_count += 1
        return self.today_generation_count


class FakeImageService(QObject):
    success = Signal(str, object)
    error = Signal(str, str)
    text_only = Signal(str, str)
    cancelled = Signal(str)
    progress = Signal(str, int, int)
    progress_stage = Signal(str, str, int, int)

    def __init__(self) -> None:
        super().__init__()
        self.busy = False
        self.calls: list[tuple[str, dict]] = []
        self.current_job_id: str | None = None
        self.counter = 0

    def _start(self, kind: str, kwargs: dict):
        if self.busy:
            return SimpleNamespace(accepted=False, job_id=self.current_job_id, reason="busy")
        self.counter += 1
        self.current_job_id = f"job-{self.counter}"
        self.busy = True
        self.calls.append((kind, kwargs))
        return SimpleNamespace(accepted=True, job_id=self.current_job_id, reason="")

    def start_generation(self, **kwargs):
        return self._start("generation", kwargs)

    def start_edit(self, **kwargs):
        return self._start("edit", kwargs)

    def complete(self, *, text: str = "ok") -> None:
        job = self.current_job_id
        self.busy = False
        self.current_job_id = None
        image = SimpleNamespace(data=png_bytes(), fmt="png", width=32, height=24)
        self.success.emit(job, SimpleNamespace(image=image, text=text, input_tokens=2, output_tokens=3))

    def fail(self, message: str = "boom") -> None:
        job = self.current_job_id
        self.busy = False
        self.current_job_id = None
        self.error.emit(job, message)

    def only_text(self, text: str = "no image") -> None:
        job = self.current_job_id
        self.busy = False
        self.current_job_id = None
        self.text_only.emit(job, text)

    def cancel(self, job_id: str | None = None) -> bool:
        if not self.busy or (job_id and job_id != self.current_job_id):
            return False
        job = self.current_job_id
        self.busy = False
        self.current_job_id = None
        self.cancelled.emit(job)
        return True


class FakeStorage:
    def __init__(self) -> None:
        self.generations = []
        self.edits = []
        self.imports = []

    def auto_save(self, result):
        self.generations.append(result)
        return Path("D:/saved/generated.png")

    def auto_save_edit(self, result):
        self.edits.append(result)
        return Path(f"D:/saved/edited.{result.fmt}")

    def save_imported(self, data: bytes, fmt: str):
        self.imports.append((data, fmt))
        return Path(f"D:/saved/imported.{fmt}")


class FailingImportStorage(FakeStorage):
    def save_imported(self, data: bytes, fmt: str):
        raise OSError("disk full")


class FakeLog:
    def __init__(self) -> None:
        self.records = []

    def write(self, level: str, message: str) -> bool:
        self.records.append((level, message))
        return True


class FakeAuth:
    def __init__(self) -> None:
        self.password: str | None = None

    def has_password(self) -> bool:
        return self.password is not None

    def set_password(self, password: str) -> None:
        self.password = password

    def verify_password(self, password: str) -> bool:
        return password == self.password


def _window() -> tuple[MainWindow, FakeSettings, FakeImageService]:
    settings = FakeSettings()
    service = FakeImageService()
    return MainWindow(settings, service, None), settings, service


def _process(app: QApplication) -> None:
    for _ in range(3):
        app.processEvents()


@pytest.mark.parametrize("model_key", [model.key for model in MODELS])
@pytest.mark.parametrize(("preset_id", "provider"), [("p1", "openrouter"), ("p2", "aihubmix")])
def test_visible_shared_parameters_are_dispatched_exactly_without_generation_preflight(
    app: QApplication, model_key: str, preset_id: str, provider: str,
) -> None:
    window, _settings, service = _window()
    window._preset_combo.setCurrentIndex(window._preset_combo.findData(preset_id))
    window._model_combo.setCurrentIndex(window._model_combo.findData(model_key))
    window._size_combo.setCurrentText("2K")
    ratio = next(button for button in window._ratio_group.buttons() if button.text() == "4:3")
    ratio.click()
    window._prompt_edit.setPlainText("a glass banana in a prism")
    assert window.begin_generation()
    request = window._current_job.request
    kind, kwargs = service.calls[-1]
    assert kind == "generation"
    assert kwargs["image_size"] == request.size == "2K"
    assert kwargs["aspect_ratio"] == request.ratio == "4:3"
    assert kwargs["provider"] == request.provider == provider
    expected_wire_id = f"google/{model_key}" if provider == "openrouter" else model_key
    assert kwargs["model_id"] == request.model_id == expected_wire_id
    assert kwargs.get("api_url") is None
    assert {"quality", "complexity", "custom_dimensions"}.isdisjoint(kwargs)
    media_notice = tr("main.job.aihubmix_images_api")
    assert (media_notice in window._log_panel.text()) == (
        provider == "aihubmix" and model_key != DEFAULT_MODEL_KEY
    )
    assert not window._size_combo.isHidden()
    assert all(not button.isHidden() for button in window._ratio_group.buttons())
    service.cancel()


def _openai_window(*, active: bool = True) -> tuple[MainWindow, FakeSettings, FakeImageService]:
    settings = FakeSettings()
    settings.presets += (ApiPreset("p3", "Official OpenAI", "openai", "api:p3"),)
    settings.keys["p3"] = "mock-openai-key"
    if active:
        settings.values["active_preset_id"] = "p3"
    service = FakeImageService()
    return MainWindow(settings, service, None), settings, service


def _select_preset(window: MainWindow, preset_id: str) -> None:
    window._preset_combo.setCurrentIndex(window._preset_combo.findData(preset_id))


def _select_ratio(window: MainWindow, ratio: str) -> None:
    next(button for button in window._ratio_group.buttons() if button.text() == ratio).click()


def _select_item(combo, value: str) -> None:
    index = combo.findData(value)
    assert index >= 0
    combo.setCurrentIndex(index)


def _set_custom_dimensions(window: MainWindow, width: str, height: str) -> None:
    _select_item(window._size_combo, OPENAI_CUSTOM_SIZE)
    window._custom_width.setText(width)
    window._custom_height.setText(height)


def _draw_test_selection(window: MainWindow) -> bytes:
    source = png_bytes(97, 73)
    window._work_bytes = source
    window._work_fmt = "png"
    window._preview.set_image(source)
    canvas = window._preview.canvas
    canvas.set_tool("brush")
    canvas.set_brush_radius(8)
    canvas._stroke_to(canvas.rect().center().toPointF())
    canvas._finish_stroke()
    assert window._preview.has_selection()
    return source


def test_openai_and_gemini_controls_restore_independently(app: QApplication) -> None:
    window, settings, _service = _openai_window(active=False)
    legacy_key = MODELS[1].key
    openai_key = OPENAI_MODELS[1].key
    window._model_combo.setCurrentIndex(window._model_combo.findData(legacy_key))
    window._size_combo.setCurrentText("4K")
    _select_ratio(window, "4:3")
    _draw_test_selection(window)
    assert window._preview._status.text() == tr("main.annotation.ready", color=tr("main.annotation.color.red"))
    _select_preset(window, "p2")
    assert not window._aihubmix_access_hint.isHidden()

    _select_preset(window, "p3")
    assert [window._model_combo.itemData(i) for i in range(window._model_combo.count())] == [
        model.key for model in OPENAI_MODELS
    ]
    assert window._model_combo.currentData() == DEFAULT_OPENAI_MODEL_KEY
    assert window._selected_ratio() == "1:1"
    assert tuple(button.text() for button in window._ratio_group.buttons()) == OPENAI_RATIOS
    assert tuple(window._size_combo.itemData(i) for i in range(window._size_combo.count())) == OPENAI_SIZES
    assert window._size_combo.currentData() == "1K"
    assert not window._openai_render_widget.isHidden()
    for combo, choices, default in (
        (window._openai_quality_combo, OPENAI_QUALITIES, "auto"),
        (window._openai_complexity_combo, OPENAI_COMPLEXITIES, "high"),
    ):
        assert tuple(combo.itemData(i) for i in range(combo.count())) == choices
        assert combo.currentData() == default
    assert window._model_release_label.text() == tr("main.model.openai_release_date", release_date="2026-11-04")
    assert window._aihubmix_access_hint.isHidden()
    assert window._annotation_guide.text() == tr("main.annotation.openai_note")
    assert window._preview._status.text() == tr("main.annotation.openai_ready")
    window._model_combo.setCurrentIndex(window._model_combo.findData(openai_key))
    _select_ratio(window, "2:3")
    assert "1024 × 1536" in window._pixel_dimensions_label.text()
    _set_custom_dimensions(window, "1808", "1024")
    assert window._ratio_widget.isHidden()
    assert not window._custom_pixels_widget.isHidden()
    assert "1808 × 1024 px（113:64）" in window._pixel_dimensions_label.text()
    window._custom_height.editingFinished.emit()
    _select_item(window._openai_quality_combo, "xhigh")
    _select_item(window._openai_complexity_combo, "low")
    assert settings.values["last_openai_custom_dimensions"] == [1808, 1024]
    assert settings.values["last_openai_ratio"] == "2:3"

    _select_preset(window, "p1")
    assert window._openai_render_widget.isHidden()
    assert window._custom_pixels_widget.isHidden()
    assert not window._ratio_widget.isHidden()
    assert window._model_combo.currentData() == legacy_key
    assert tuple(button.text() for button in window._ratio_group.buttons()) == RATIOS
    assert window._size_combo.currentText() == "4K"
    assert window._selected_ratio() == "4:3"
    assert "4736 × 3552" in window._pixel_dimensions_label.text()
    _select_preset(window, "p3")
    restored = MainWindow(settings, FakeImageService())
    for current in (window, restored):
        assert current._preset_combo.currentData() == "p3"
        assert current._model_combo.currentData() == openai_key
        assert current._size_combo.currentData() == OPENAI_CUSTOM_SIZE
        assert current._selected_output_geometry() == (OPENAI_CUSTOM_SIZE, "113:64", (1808, 1024))
        assert current._openai_quality_combo.currentData() == "xhigh"
        assert current._openai_complexity_combo.currentData() == "low"
        _select_item(current._size_combo, "2K")
        assert current._selected_ratio() == "2:3"
        assert "1344 × 2016" in current._pixel_dimensions_label.text()
        _select_preset(current, "p2")
        assert current._model_combo.currentData() == legacy_key
        assert current._size_combo.currentText() == "4K"
        assert current._selected_ratio() == "4:3"
        current.close()


@pytest.mark.parametrize("model", OPENAI_MODELS, ids=lambda model: model.key)
def test_openai_generation_uses_exact_model_and_geometry(app: QApplication, model) -> None:
    window, _settings, service = _openai_window()
    window._model_combo.setCurrentIndex(window._model_combo.findData(model.key))
    _select_item(window._size_combo, "4K")
    _select_ratio(window, "16:9")
    _select_item(window._openai_quality_combo, "max")
    _select_item(window._openai_complexity_combo, "medium")
    assert "3840 × 2160" in window._pixel_dimensions_label.text()
    window._prompt_edit.setPlainText("a glass prism on a paper background")

    assert window.begin_generation()
    request = window._current_job.request
    kind, kwargs = service.calls[-1]
    assert kind == "generation"
    assert kwargs["provider"] == request.provider == "openai"
    assert kwargs["model_id"] == request.model_id == model.key
    assert kwargs["image_size"] == request.size == "4K"
    assert kwargs["aspect_ratio"] == request.ratio == "16:9"
    assert kwargs["quality"] == request.openai_quality == "max"
    assert kwargs["complexity"] == request.openai_complexity == "medium"
    assert kwargs["custom_dimensions"] is request.custom_dimensions is None
    assert kwargs["api_url"] is None
    assert tr("main.job.aihubmix_images_api") not in window._log_panel.text()
    service.cancel()
    window.close()


@pytest.mark.parametrize("rebind_provider", [False, True])
def test_openai_edit_preflight_sends_original_and_selection_only(
    app: QApplication, monkeypatch: pytest.MonkeyPatch, rebind_provider: bool,
) -> None:
    window, settings, service = _openai_window()
    # Simulate the console having been used before the modal. Its old copy must
    # not shadow a later authoritative settings change without a console signal.
    window._set_runtime_console_presets(settings.presets, "p3")
    source = _draw_test_selection(window)
    window._edit_prompt.setPlainText("replace the selected area with gold")
    _set_custom_dimensions(window, "1792", "768")
    _select_item(window._openai_quality_combo, "high")
    _select_item(window._openai_complexity_combo, "low")
    captured = []
    key_lookups = []

    def resolve(preset_id):
        key_lookups.append(preset_id)
        return settings.keys[preset_id]

    def no_guide():
        pytest.fail("OpenAI must not construct the Gemini color guide")

    def accept(dialog) -> int:
        assert not key_lookups
        assert dialog.summary[tr("preflight.field.wire_source_format")] == "PNG"
        assert dialog.summary[tr("preflight.field.selection_mask")] == tr("preflight.selection_mask.openai")
        assert dialog.summary[tr("preflight.field.wire_policy")] == tr("preflight.wire_policy.openai")
        assert dialog.summary[tr("preflight.field.requested_pixels")] == "1792 × 768 px"
        assert dialog.summary[tr("openai.field.quality")] == tr("openai.quality.high")
        assert dialog.summary[tr("openai.field.complexity")] == tr("openai.complexity.low")
        assert tr("preflight.field.annotation_format") not in dialog.summary
        assert len(dialog.findChildren(QFrame, "previewCard")) == 2
        captured.append(dialog.request)
        # Modal returns the reviewed snapshot, never the newer controls.
        _select_item(window._size_combo, "2K")
        _select_item(window._openai_quality_combo, "auto")
        _select_item(window._openai_complexity_combo, "high")
        if rebind_provider:
            settings.presets = (*settings.presets[:2], ApiPreset("p3", "New provider", "aihubmix", "api:p3"))
        settings.keys["p3"] = "rotated-mock-key"
        return QDialog.DialogCode.Accepted

    monkeypatch.setattr(settings, "get_api_key", resolve)
    monkeypatch.setattr(window._preview, "get_annotated_bytes", no_guide)
    monkeypatch.setattr("banana_prism.ui.main_window.PreflightDialog.exec", accept)
    if rebind_provider:
        assert not window.begin_edit()
        assert not service.calls and not key_lookups
        assert tr("main.error.api.preset_changed") in window._log_panel.text()
    else:
        assert window.begin_edit()
        kind, kwargs = service.calls[-1]
        request = captured[0]
        assert kind == "edit"
        assert request is window._current_job.request
        assert key_lookups == ["p3"]
        assert kwargs["api_key"] == "rotated-mock-key"
        assert kwargs["provider"] == request.provider == "openai"
        assert kwargs["model_id"] == request.model_id == DEFAULT_OPENAI_MODEL_KEY
        assert kwargs["image_size"] == request.size == OPENAI_CUSTOM_SIZE
        assert kwargs["aspect_ratio"] == request.ratio == "7:3"
        assert kwargs["custom_dimensions"] == request.custom_dimensions == (1792, 768)
        assert kwargs["quality"] == request.openai_quality == "high"
        assert kwargs["complexity"] == request.openai_complexity == "low"
        assert kwargs["original_image"] == request.source_image_bytes == source
        assert kwargs["annotated_image"] == request.annotated_image_bytes == b""
        assert kwargs["selection_mask"] == request.selection_mask_bytes
        mask = QImage.fromData(kwargs["selection_mask"])
        assert mask.size() == QImage.fromData(source).size()
        assert mask.pixelColor(mask.width() // 2, mask.height() // 2).red() == 255
        assert mask.pixelColor(0, 0).red() == 0
        service.cancel()
    window.close()


@pytest.mark.parametrize("operation", ["generate", "enqueue", "edit"])
def test_openai_prompt_limit_blocks_requests_before_key_lookup(
    app: QApplication, monkeypatch: pytest.MonkeyPatch, operation: str,
) -> None:
    window, settings, service = _openai_window()
    warnings = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *_args: warnings.append(_args[-1]))
    monkeypatch.setattr(settings, "get_api_key", lambda *_args: pytest.fail("must not resolve API key"))
    prompt = "a" * (OPENAI_PROMPT_MAX_CHARS + 1)
    if operation == "edit":
        _draw_test_selection(window)
        window._edit_prompt.setPlainText(prompt)
        assert not window.begin_edit()
    else:
        window._prompt_edit.setPlainText(prompt)
        if operation == "generate":
            assert not window.begin_generation()
        else:
            window._on_add_queue()
    assert not service.calls and not window._queue
    assert warnings == [tr("main.error.prompt.too_long_openai", limit=OPENAI_PROMPT_MAX_CHARS)]
    window.close()


@pytest.mark.parametrize(("operation", "width", "height"), [
    ("generate", "38400", "2160"),
    ("enqueue", "1537", "1024"),
    ("edit", "3840", "3840"),
])
def test_invalid_openai_size_does_not_send_or_lose_saved_pair(
    app: QApplication, monkeypatch: pytest.MonkeyPatch, operation: str, width: str, height: str,
) -> None:
    window, settings, service = _openai_window()
    _set_custom_dimensions(window, "1808", "1024")
    window._custom_height.editingFinished.emit()
    _set_custom_dimensions(window, width, height)
    window._custom_height.editingFinished.emit()
    assert window._custom_width.text() == width and window._custom_height.text() == height
    assert window._pixel_dimensions_label.text() == window._openai_custom_size_help()
    assert settings.values["last_openai_custom_dimensions"] == [1808, 1024]
    warnings = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *_args: warnings.append(_args[-1]))
    monkeypatch.setattr(settings, "get_api_key", lambda *_args: pytest.fail("must not resolve API key"))
    monkeypatch.setattr(window, "_confirm_request", lambda *_args, **_kw: pytest.fail("must not confirm"))
    if operation == "edit":
        _draw_test_selection(window)
        window._edit_prompt.setPlainText("make this area brighter")
        assert not window.begin_edit()
    else:
        window._prompt_edit.setPlainText("a prism on paper")
        if operation == "generate":
            assert not window.begin_generation()
        else:
            window._on_add_queue()
    assert not service.calls and not window._queue
    assert warnings == [window._openai_custom_size_help()]
    window.close()


def test_network_progress_shows_upload_generation_and_download_stages(
    app: QApplication,
) -> None:
    window, _settings, service = _window()
    window._prompt_edit.setPlainText("staged progress")
    assert window.begin_generation()
    job_id = service.current_job_id
    assert job_id

    service.progress_stage.emit(job_id, "uploading", 50, 100)
    assert "上传请求 50%" in window._job_status_label.text()
    service.progress_stage.emit(job_id, "generating", 0, -1)
    assert "服务商正在生成" in window._job_status_label.text()
    service.progress_stage.emit(job_id, "downloading", 75, 100)
    assert "接收结果 75%" in window._job_status_label.text()
    service.cancel()


def test_output_controls_restore_persist_and_show_estimated_pixels(
    app: QApplication,
) -> None:
    settings = FakeSettings()
    settings.values.update(
        {
            "last_size_index": 1,
            "last_ratio": "4:3",
            "last_output_format": "jpeg",
            "last_output_dpi": 150,
            "last_annotation_color": "green",
        }
    )
    window = MainWindow(settings, FakeImageService())

    assert window._size_combo.currentText() == "2K"
    assert window._selected_ratio() == "4:3"
    assert window._selected_output_format() == "jpeg"
    assert window._selected_output_dpi() == 150.0
    assert window._selected_annotation_color() == "green"
    assert window._preview.annotation_color == "green"
    assert "2368 × 1776" in window._pixel_dimensions_label.text()

    window._output_format_combo.setCurrentIndex(
        window._output_format_combo.findData("png")
    )
    window._output_dpi_combo.setCurrentIndex(
        window._output_dpi_combo.findData(96)
    )
    assert settings.values["last_output_format"] == "png"
    assert settings.values["last_output_dpi"] == 96.0
    window._annotation_color_combo.setCurrentIndex(
        window._annotation_color_combo.findData("magenta")
    )
    assert settings.values["last_annotation_color"] == "magenta"
    assert window._preview.annotation_color == "magenta"


def test_default_sidebar_controls_fit_inside_horizontal_viewport(app: QApplication) -> None:
    window, _settings, _service = _window()
    window.resize(1510, 920)
    window.show()
    _process(app)
    scroll = window.findChild(QScrollArea, "controlScroll")
    assert scroll is not None
    viewport = scroll.viewport()
    for control in (
        window._preset_combo,
        window._model_combo,
        window._output_format_combo,
        window._output_dpi_combo,
        *window._ratio_group.buttons(),
    ):
        top_left = control.mapTo(viewport, QPoint(0, 0))
        assert top_left.x() >= 0
        assert top_left.x() + control.width() <= viewport.width()
    window._set_ui_mode("edit")
    _process(app)
    top_left = window._annotation_color_combo.mapTo(viewport, QPoint(0, 0))
    assert top_left.x() >= 0
    assert top_left.x() + window._annotation_color_combo.width() <= viewport.width()
    window.close()


def test_model_selection_labels_and_release_dates_follow_current_preset(app: QApplication) -> None:
    window, settings, _service = _window()
    combo = window._model_combo
    dates = window._model_release_label
    keys = [model.key for model in MODELS]
    names = ["Gemini Nano Banana 3", "Gemini Nano Banana 2.1", "Gemini 3.1 Flash Image"]
    assert [combo.itemData(i) for i in range(combo.count())] == keys
    assert combo.currentData() == DEFAULT_MODEL_KEY
    window._size_combo.setCurrentText("4K")

    for i, model in enumerate(MODELS):
        window._preset_combo.setCurrentIndex(window._preset_combo.findData("p1"))
        combo.setCurrentIndex(i)
        assert [combo.itemText(j) for j in range(combo.count())] == [f"google/{key}" for key in keys]
        assert dates.text() == tr(
            "main.model.release_dates", google_date=model.google_release_date,
            provider="OpenRouter", platform_date=model.openrouter_release_date,
        )
        window._preset_combo.setCurrentIndex(window._preset_combo.findData("p2"))
        assert [combo.itemText(j) for j in range(combo.count())] == names
        assert combo.currentData() == settings.values["last_model_key"] == model.key
        assert dates.text() == tr(
            "main.model.release_dates", google_date=model.google_release_date,
            provider="AiHubMix", platform_date=model.aihubmix_release_date,
        )
        assert [window._size_combo.itemText(j) for j in range(window._size_combo.count())] == ["1K", "2K", "4K"]
        assert window._size_combo.currentText() == "4K"

    window._model_combo.setCurrentIndex(1)
    restored = MainWindow(settings, FakeImageService())
    assert restored._model_combo.currentData() == keys[1]
    assert restored._model_combo.currentText() == names[1]
    assert restored._model_release_label.text() == dates.text()


def test_media_permission_hint_is_scoped_and_only_opens_settings_on_click(
    app: QApplication, monkeypatch: pytest.MonkeyPatch,
) -> None:
    opened = []
    monkeypatch.setattr(QDesktopServices, "openUrl", lambda url: opened.append(url.toString()))
    window, settings, service = _window()
    hint = window._aihubmix_access_hint
    url = "https://console.aihubmix.com/async-tasks"
    assert "同步" in hint.text() and "异步任务" in hint.text()
    assert f'href="{url}"' in hint.text()
    for preset_id in ("p2", "p1", "p2"):
        window._preset_combo.setCurrentIndex(window._preset_combo.findData(preset_id))
        for model in MODELS:
            window._model_combo.setCurrentIndex(window._model_combo.findData(model.key))
            assert (not hint.isHidden()) == (preset_id == "p2" and model.aihubmix_media)
    assert opened == []
    window._model_combo.setCurrentIndex(window._model_combo.findData("gemini-nano-banana-3"))
    hint.linkActivated.emit(url)
    assert opened == [url]
    settings.presets = ()
    window._refresh_presets()
    assert hint.isHidden()
    assert not service.calls
    window.close()


def test_no_preset_displays_neutral_names_and_only_google_date(
    app: QApplication, monkeypatch: pytest.MonkeyPatch,
) -> None:
    window, settings, service = _window()
    settings.presets = ()
    window._refresh_presets()
    for index, model in enumerate(MODELS):
        window._model_combo.setCurrentIndex(index)
        assert window._model_combo.currentText() == tr(model.label_key)
        assert window._model_release_label.text() == tr(
            "main.model.google_release_date", google_date=model.google_release_date,
        )
    monkeypatch.setattr(QMessageBox, "warning", lambda *args: QMessageBox.StandardButton.Ok)
    window._prompt_edit.setPlainText("no credential")
    assert not window.begin_generation()
    assert not service.calls


@pytest.mark.parametrize(("preset_id", "expected_id"), [
    ("p1", "google/gemini-nano-banana-2.1"), ("p2", "gemini-nano-banana-2.1"),
])
def test_edit_mandatory_preflight_sends_same_request_and_png_guide(
    app: QApplication, monkeypatch: pytest.MonkeyPatch, preset_id: str, expected_id: str,
) -> None:
    window, _settings, service = _window()
    window._preset_combo.setCurrentIndex(window._preset_combo.findData(preset_id))
    window._model_combo.setCurrentIndex(window._model_combo.findData("gemini-nano-banana-2.1"))
    source = png_bytes(96, 72)
    window._work_bytes = source
    window._work_fmt = "png"
    window._work_source_dpi = (144.0, 144.0)
    window._preview.set_image(source)
    canvas = window._preview.canvas
    canvas.set_tool("brush")
    canvas.set_brush_radius(8)
    canvas._stroke_to(canvas.rect().center().toPointF())
    canvas._finish_stroke()
    window._edit_prompt.setPlainText("turn this area into polished gold")
    window._size_combo.setCurrentText("4K")
    next(button for button in window._ratio_group.buttons() if button.text() == "3:2").click()
    window._annotation_color_combo.setCurrentIndex(
        window._annotation_color_combo.findData("green")
    )

    captured = []

    def accept(dialog) -> int:
        captured.append(dialog.request)
        assert dialog.summary[tr("preflight.field.model")].endswith(f" · {expected_id}")
        return QDialog.DialogCode.Accepted

    monkeypatch.setattr("banana_prism.ui.main_window.PreflightDialog.exec", accept)
    assert window.begin_edit()
    kind, kwargs = service.calls[-1]
    assert kind == "edit"
    assert kwargs["annotated_image"].startswith(b"\x89PNG\r\n\x1a\n")
    assert kwargs["selection_mask"].startswith(b"\x89PNG\r\n\x1a\n")
    mask = QImage.fromData(kwargs["selection_mask"])
    assert mask.size() == QImage.fromData(source).size()
    assert mask.pixelColor(mask.width() // 2, mask.height() // 2).red() == 255
    assert mask.pixelColor(0, 0).red() == 0
    assert kwargs["annotation_color"] == "green"
    assert kwargs["model_id"] == captured[0].model_id == expected_id
    assert kwargs.get("api_url") is None
    assert kwargs["image_size"] == "4K"
    assert kwargs["aspect_ratio"] == "3:2"
    assert captured[0] is window._current_job.request
    assert captured[0].source_dpi == (144.0, 144.0)
    assert captured[0].wire_source_fmt == "jpeg"
    assert captured[0].selection_mask_bytes == kwargs["selection_mask"]
    assert captured[0].annotation_color == "green"
    service.cancel()


def test_queue_freezes_preset_and_pauses_after_three_consecutive_failures(app: QApplication) -> None:
    window, _settings, service = _window()
    for index in range(4):
        window._prompt_edit.setPlainText(f"queued prompt {index}")
        window._on_add_queue()
    window._preset_combo.setCurrentIndex(window._preset_combo.findData("p2"))

    window._on_start_queue()
    assert service.calls[-1][1]["provider"] == "openrouter"
    for expected_failures in range(1, 4):
        service.fail(f"failure {expected_failures}")
        _process(app)
        assert sum(task.status == QueueStatus.FAILED for task in window._queue) == expected_failures
    assert not window._queue_running
    assert window._queue[3].status == QueueStatus.PENDING
    assert "连续失败 3 次" in window._log_panel.text()


def test_queue_freezes_preset_id_but_pairs_current_provider_with_latest_key(
    app: QApplication,
) -> None:
    window, settings, service = _window()
    window._model_combo.setCurrentIndex(window._model_combo.findData("gemini-nano-banana-2.1"))
    window._prompt_edit.setPlainText("queued with a stable preset id")
    window._on_add_queue()
    frozen = window._queue[0]
    window._model_combo.setCurrentIndex(window._model_combo.findData(DEFAULT_MODEL_KEY))

    settings.presets = (
        ApiPreset("p1", "Preset One Updated", "aihubmix", "api:p1"),
        settings.presets[1],
    )
    settings.keys["p1"] = "latest-aihubmix-key"
    window._on_start_queue()

    kind, kwargs = service.calls[-1]
    assert kind == "generation"
    assert frozen.preset_id == "p1"
    assert kwargs["provider"] == "aihubmix"
    assert kwargs["api_key"] == "latest-aihubmix-key"
    assert kwargs["model_id"] == frozen.model_key == "gemini-nano-banana-2.1"
    assert window._current_job.request.model_id == kwargs["model_id"]
    assert kwargs.get("api_url") is None
    service.cancel()


@pytest.mark.parametrize(("size", "ratio", "pair"), [
    ("4K", "9:16", None), (OPENAI_CUSTOM_SIZE, "113:64", (1808, 1024)),
])
def test_openai_queue_freezes_model_geometry_and_uses_latest_openai_key(app: QApplication, size, ratio, pair) -> None:
    window, settings, service = _openai_window()
    if pair is None:
        _select_item(window._size_combo, size)
        _select_ratio(window, ratio)
    else:
        _set_custom_dimensions(window, str(pair[0]), str(pair[1]))
    _select_item(window._openai_quality_combo, "low")
    _select_item(window._openai_complexity_combo, "medium")
    window._prompt_edit.setPlainText("queued with OpenAI")
    window._on_add_queue()
    frozen = window._queue[0]
    _set_custom_dimensions(window, "1536", "864")
    _select_item(window._size_combo, "2K")
    _select_ratio(window, "3:2")
    _select_item(window._openai_quality_combo, "max")
    _select_item(window._openai_complexity_combo, "high")
    _select_preset(window, "p2")
    settings.keys["p3"] = "updated-mock-openai-key"
    window._on_start_queue()
    kind, kwargs = service.calls[-1]
    assert kind == "generation"
    assert kwargs["provider"] == "openai"
    assert kwargs["model_id"] == frozen.model_key == DEFAULT_OPENAI_MODEL_KEY
    assert frozen.size_index is None
    assert kwargs["image_size"] == frozen.openai_size == size
    assert kwargs["aspect_ratio"] == frozen.ratio == ratio
    assert kwargs["custom_dimensions"] == frozen.custom_dimensions == pair
    assert kwargs["quality"] == frozen.openai_quality == "low"
    assert kwargs["complexity"] == frozen.openai_complexity == "medium"
    assert kwargs["api_key"] == "updated-mock-openai-key"
    service.cancel()
    window.close()


@pytest.mark.parametrize(("invalid", "error_key"), [
    ("rebind_openai", "main.queue.model_unavailable"),
    ("rebind_gemini", "main.queue.model_unavailable"),
    ("size", "main.queue.unsupported_size"),
    ("ratio", "main.queue.unsupported_ratio"),
])
def test_openai_queue_rejects_incompatible_changes_before_reading_key(
    app: QApplication, monkeypatch: pytest.MonkeyPatch, invalid: str, error_key: str,
) -> None:
    window, settings, service = _openai_window(active=invalid != "rebind_openai")
    window._set_runtime_console_presets(settings.presets, settings.values["active_preset_id"])
    window._prompt_edit.setPlainText("queued before incompatible changes")
    window._on_add_queue()
    task = window._queue[0]
    monkeypatch.setattr(settings, "get_api_key", lambda *_args: pytest.fail("must not resolve API key"))
    if invalid.startswith("rebind_"):
        provider = "openai" if invalid == "rebind_openai" else "openrouter"
        settings.presets = tuple(
            ApiPreset(p.preset_id, p.name, provider, p.credential_ref)
            if p.preset_id == task.preset_id else p for p in settings.presets
        )
    elif invalid == "size":
        task.openai_size = "8K"
    else:
        task.ratio = "4:1"
    window._on_start_queue()
    _process(app)
    assert not service.calls
    assert task.status == QueueStatus.FAILED
    assert task.error_message == tr(error_key)
    window.close()


def test_queue_rejects_retired_model_without_sending_a_substitute(app: QApplication) -> None:
    window, _settings, service = _window()
    window._prompt_edit.setPlainText("queued before a model retired")
    window._on_add_queue()
    task = window._queue[0]
    task.model_key = "retired-model"
    window._on_start_queue()
    _process(app)
    assert not service.calls
    assert task.status == QueueStatus.FAILED
    assert task.error_message == tr("main.queue.model_unavailable")


def test_queue_freezes_output_encoding_choices(app: QApplication) -> None:
    window, _settings, service = _window()
    window._output_format_combo.setCurrentIndex(
        window._output_format_combo.findData("jpeg")
    )
    window._output_dpi_combo.setCurrentIndex(window._output_dpi_combo.findData(96))
    window._prompt_edit.setPlainText("freeze jpeg at 96 dpi")
    window._on_add_queue()

    frozen = window._queue[0]
    window._output_format_combo.setCurrentIndex(
        window._output_format_combo.findData("png")
    )
    window._output_dpi_combo.setCurrentIndex(window._output_dpi_combo.findData(300))
    window._on_start_queue()

    request = window._current_job.request
    assert frozen.output_format == request.requested_output_format == "jpeg"
    assert frozen.output_dpi == request.requested_dpi == 96.0
    service.cancel()


def test_ten_queue_items_run_strictly_once_and_serially(app: QApplication) -> None:
    window, _settings, service = _window()
    for index in range(10):
        window._prompt_edit.setPlainText(f"serial item {index}")
        window._on_add_queue()

    window._on_start_queue()
    for expected_calls in range(1, 11):
        assert len(service.calls) == expected_calls
        assert sum(task.status == QueueStatus.RUNNING for task in window._queue) == 1
        service.complete(text=f"done {expected_calls}")
        _process(app)

    assert len(service.calls) == 10
    assert all(task.status == QueueStatus.DONE for task in window._queue)
    assert not window._queue_running


def test_text_only_advances_queue_and_cancelled_is_retryable(app: QApplication) -> None:
    window, _settings, service = _window()
    for prompt in ("first", "second"):
        window._prompt_edit.setPlainText(prompt)
        window._on_add_queue()
    window._on_start_queue()
    service.only_text("I cannot draw that")
    _process(app)
    assert window._queue[0].status == QueueStatus.FAILED
    assert len(service.calls) == 2
    window._on_stop_queue()
    assert window._queue[1].status == QueueStatus.CANCELLED
    window._on_retry_queue()
    assert window._queue[0].status in {QueueStatus.PENDING, QueueStatus.RUNNING}


@pytest.mark.parametrize("mutation", ["remove_previous", "clear_completed"])
def test_queue_terminal_tracks_running_task_identity_after_rows_move(
    app: QApplication,
    monkeypatch: pytest.MonkeyPatch,
    mutation: str,
) -> None:
    window, _settings, service = _window()
    for prompt in ("first", "second"):
        window._prompt_edit.setPlainText(prompt)
        window._on_add_queue()
    window._on_start_queue()
    service.complete(text="first done")
    _process(app)
    running = window._queue[1]
    assert window._queue[0].status == QueueStatus.DONE
    assert running.status == QueueStatus.RUNNING

    if mutation == "clear_completed":
        window._on_clear_queue()
    else:
        class RemoveMenu:
            def __init__(self, *_args) -> None:
                self.actions: list[object] = []

            def addAction(self, _text: str) -> object:
                action = object()
                self.actions.append(action)
                return action

            def exec(self, *_args) -> object:
                return self.actions[0]

        monkeypatch.setattr("banana_prism.ui.main_window.QMenu", RemoveMenu)
        first_item = window._queue_list.item(0)
        position = window._queue_list.visualItemRect(first_item).center()
        window._queue_context_menu(position)

    assert window._queue == [running]
    service.complete(text="second done")
    _process(app)

    assert running.status == QueueStatus.DONE
    assert window._queue == [running]
    assert not window._queue_running


def test_close_cancels_active_job_before_later_close(app: QApplication, monkeypatch: pytest.MonkeyPatch) -> None:
    window, _settings, service = _window()
    window._prompt_edit.setPlainText("running")
    assert window.begin_generation(confirm=False)
    monkeypatch.setattr(
        QMessageBox,
        "question",
        lambda *args, **kwargs: QMessageBox.StandardButton.Yes,
    )
    event = QCloseEvent()
    window.closeEvent(event)
    _process(app)
    assert not service.busy
    assert window._current_job is None
    assert window._close_confirmed


@pytest.mark.parametrize("size", ["1K", "2K", "4K"])
def test_generation_embeds_300_dpi_for_every_size_without_rescaling(
    app: QApplication,
    size: str,
) -> None:
    settings = FakeSettings()
    service = FakeImageService()
    storage = FakeStorage()
    log = FakeLog()
    window = MainWindow(settings, service, storage, log_service=log)
    window._size_combo.setCurrentText(size)
    window._prompt_edit.setPlainText("dpi test")
    assert window.begin_generation()
    service.complete()

    assert len(storage.generations) == 1
    result = storage.generations[0]
    assert result.request.size == size
    assert result.output_dpi == (300.0, 300.0)
    decoded = QImage.fromData(result.image_bytes)
    assert (decoded.width(), decoded.height()) == (32, 24)
    assert decoded.dotsPerMeterX() * 0.0254 == pytest.approx(300.0, abs=0.1)
    assert result.saved_path == "D:\\saved\\generated.png" or result.saved_path == "D:/saved/generated.png"
    assert any("已保存" in message for _level, message in log.records)
    route_messages = [message for _level, message in log.records if "Images API" in message]
    assert bool(route_messages) is (size == "4K")


def test_generation_uses_selected_jpeg_and_dpi_without_rescaling(
    app: QApplication,
) -> None:
    service = FakeImageService()
    storage = FakeStorage()
    window = MainWindow(FakeSettings(), service, storage)
    window._output_format_combo.setCurrentIndex(
        window._output_format_combo.findData("jpeg")
    )
    window._output_dpi_combo.setCurrentIndex(window._output_dpi_combo.findData(150))
    window._prompt_edit.setPlainText("jpeg export")

    assert window.begin_generation()
    service.complete()

    result = storage.generations[0]
    assert result.request.requested_output_format == "jpeg"
    assert result.request.requested_dpi == 150.0
    assert result.fmt == "jpeg"
    assert result.image_bytes.startswith(b"\xff\xd8\xff")
    assert (result.width, result.height) == (32, 24)
    assert result.output_dpi == (150.0, 150.0)


@pytest.mark.parametrize("fmt", ["png", "jpeg", "webp", "bmp"])
def test_generation_container_records_real_300_dpi_readback_and_dimensions(
    app: QApplication,
    tmp_path: Path,
    fmt: str,
) -> None:
    log = FakeLog()
    window = MainWindow(
        FakeSettings(),
        FakeImageService(),
        FakeStorage(),
        log_service=log,
    )
    request = GenerationRequest(
        prompt="container dpi",
        model_id="google/gemini-test-image",
        model_short_name="NanoBanana",
        size="1K",
        ratio="4:3",
        preset_id="p1",
        provider="openrouter",
    )
    result = GenerationResult(
        image_bytes=image_bytes(fmt, 71, 53),
        fmt=fmt,
        width=71,
        height=53,
        request=request,
    )

    encoded = window._apply_output_encoding(
        result,
        dpi=300.0,
        target_fmt=fmt,
        jpeg_quality=95,
    )
    image_path = FileService(save_dir=tmp_path / fmt).auto_save(encoded)
    persisted = QImage.fromData(image_path.read_bytes())
    metadata = json.loads(
        image_path.with_suffix(".json").read_text(encoding="utf-8")
    )

    assert not persisted.isNull()
    assert (persisted.width(), persisted.height()) == (71, 53)
    actual = (
        persisted.dotsPerMeterX() * 0.0254,
        persisted.dotsPerMeterY() * 0.0254,
    )
    if all(value > 0 for value in actual):
        expected = tuple(
            300.0 if abs(value - 300.0) <= 0.1 else round(value, 4)
            for value in actual
        )
        assert encoded.output_dpi == expected
        assert metadata["output_dpi"] == list(expected)
        if expected != (300.0, 300.0):
            assert any("按回读值" in message for _level, message in log.records)
    else:
        assert encoded.output_dpi is None
        assert metadata["output_dpi"] is None
        assert any("编码回读没有有效 DPI" in message for _level, message in log.records)


def test_generation_saves_and_reports_matching_json_sidecar(
    app: QApplication, tmp_path: Path
) -> None:
    settings = FakeSettings()
    service = FakeImageService()
    storage = FileService(save_dir=tmp_path)
    log = FakeLog()
    window = MainWindow(settings, service, storage, log_service=log)
    window._prompt_edit.setPlainText("legacy sidecar compatibility")

    assert window.begin_generation()
    service.complete(text="provider explanation")

    assert window._last_result is not None
    image_path = Path(window._last_result.saved_path or "")
    sidecar_path = image_path.with_suffix(".json")
    assert image_path.is_file()
    assert sidecar_path.is_file()
    assert image_path.stem == sidecar_path.stem
    assert image_path.parent == sidecar_path.parent
    assert any(
        "参数 JSON 已同步保存" in message and str(sidecar_path) in message
        for _level, message in log.records
    )


def test_edit_reencodes_to_selected_jpeg_at_300_dpi_and_uses_edit_save(
    app: QApplication, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = FakeSettings()
    service = FakeImageService()
    storage = FakeStorage()
    window = MainWindow(settings, service, storage)
    source = image_bytes("JPEG", 80, 60)
    window._work_bytes = source
    window._work_fmt = "jpeg"
    window._output_format_combo.setCurrentIndex(
        window._output_format_combo.findData("jpeg")
    )
    window._preview.set_image(source)
    canvas = window._preview.canvas
    canvas.set_tool("brush")
    canvas._stroke_to(canvas.rect().center().toPointF())
    canvas._finish_stroke()
    window._edit_prompt.setPlainText("edit")
    monkeypatch.setattr(
        "banana_prism.ui.main_window.PreflightDialog.exec",
        lambda _dialog: QDialog.DialogCode.Accepted,
    )
    assert window.begin_edit()
    service.complete()

    assert len(storage.edits) == 1
    result = storage.edits[0]
    assert result.fmt == "jpeg"
    assert result.image_bytes.startswith(b"\xff\xd8\xff")
    assert result.output_dpi == (300.0, 300.0)
    assert QImage.fromData(result.image_bytes).dotsPerMeterX() * 0.0254 == pytest.approx(300.0, abs=0.1)


def test_webp_source_edit_uses_selected_png_output(
    app: QApplication,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    storage = FakeStorage()
    service = FakeImageService()
    window = MainWindow(FakeSettings(), service, storage)
    source = image_bytes("WEBP", 80, 60)
    window._work_bytes = source
    window._work_fmt = "webp"
    window._preview.set_image(source)
    canvas = window._preview.canvas
    canvas.set_tool("brush")
    canvas._stroke_to(canvas.rect().center().toPointF())
    canvas._finish_stroke()
    window._edit_prompt.setPlainText("edit")
    monkeypatch.setattr(
        "banana_prism.ui.main_window.PreflightDialog.exec",
        lambda _dialog: QDialog.DialogCode.Accepted,
    )

    assert window.begin_edit()
    service.complete()

    result = storage.edits[0]
    assert result.request.source_fmt == "webp"
    assert result.request.requested_output_format == "png"
    assert result.fmt == "png"
    assert result.image_bytes.startswith(b"\x89PNG\r\n\x1a\n")
    assert result.output_dpi == (300.0, 300.0)


def test_import_is_immediately_archived_without_losing_work_image(
    app: QApplication, tmp_path: Path
) -> None:
    settings = FakeSettings()
    storage = FakeStorage()
    window = MainWindow(settings, FakeImageService(), storage)
    source = tmp_path / "source.png"
    source.write_bytes(png_bytes(45, 30))
    assert window.import_image(str(source))
    assert storage.imports == [(source.read_bytes(), "png")]
    assert window._preview.has_image()
    assert window._work_saved_path == "D:\\saved\\imported.png" or window._work_saved_path == "D:/saved/imported.png"
    assert "已归档" in window._source_label.text()


@pytest.mark.parametrize("orientation", range(2, 9))
def test_exif_oriented_jpeg_uses_lossless_normalised_working_coordinates(
    app: QApplication,
    tmp_path: Path,
    orientation: int,
) -> None:
    source = tmp_path / f"orientation-{orientation}.jpg"
    pil = PILImage.new("RGB", (40, 20), "black")
    for x in range(40):
        for y in range(20):
            pil.putpixel((x, y), (x * 5, y * 10, (x + y) * 3))
    exif = PILImage.Exif()
    exif[274] = orientation
    pil.save(source, "JPEG", quality=95, subsampling=0, exif=exif)
    original = source.read_bytes()

    expected_reader = QImageReader(str(source))
    expected_reader.setAutoTransform(True)
    expected = expected_reader.read()
    assert not expected.isNull()

    storage = FakeStorage()
    window = MainWindow(FakeSettings(), FakeImageService(), storage)
    assert window.import_image(str(source))

    working = QImage.fromData(window._work_bytes)
    assert not working.isNull()
    assert working.size() == expected.size()
    for point in ((0, 0), (working.width() - 1, 0), (0, working.height() - 1)):
        assert working.pixelColor(*point) == expected.pixelColor(*point)
    assert window._work_bytes.startswith(b"\x89PNG\r\n\x1a\n")
    assert window._work_fmt == "jpeg"
    assert storage.imports[-1] == (window._work_bytes, "png")
    assert source.read_bytes() == original


def test_import_archive_failure_keeps_loaded_work_image(app: QApplication, tmp_path: Path) -> None:
    window = MainWindow(FakeSettings(), FakeImageService(), FailingImportStorage())
    source = tmp_path / "still-usable.png"
    source.write_bytes(png_bytes(22, 18))
    assert window.import_image(str(source))
    assert window._preview.has_image()
    assert window._work_bytes == source.read_bytes()
    assert window._work_saved_path is None
    assert "归档失败" in window._log_panel.text()


def test_console_password_setup_then_verifies_every_entry(
    app: QApplication, monkeypatch: pytest.MonkeyPatch
) -> None:
    auth = FakeAuth()
    window = MainWindow(FakeSettings(), FakeImageService(), auth_service=auth)

    def setup(dialog) -> int:
        dialog.password_edit.setText("banana7")
        dialog.confirm_edit.setText("banana7")
        return QDialog.DialogCode.Accepted

    monkeypatch.setattr("banana_prism.ui.main_window.PasswordDialog.exec", setup)
    assert window._console_access_allowed()
    assert auth.password == "banana7"
    monkeypatch.setattr(
        "banana_prism.ui.main_window.PasswordDialog.get_password",
        lambda *args, **kwargs: ("banana7", True),
    )
    assert window._console_access_allowed()


def test_workspace_has_version_and_no_visible_menu_or_manual_save(app: QApplication) -> None:
    window, _settings, _service = _window()
    assert f"v{__version__}" in window.windowTitle()
    assert not window.menuBar().actions()
    assert not hasattr(window, "save_action")
    assert window.findChild(type(window._gen_btn), "sidebarImportButton") is not None


def test_provider_echoed_credential_is_redacted_from_every_copyable_ui(
    app: QApplication,
) -> None:
    secret = "opaque-provider-key-12345"
    register_process_secret(secret)
    window, _settings, service = _window()
    window._prompt_edit.setPlainText("safe prompt")
    assert window.begin_generation()
    service.fail(f"provider echoed {secret}")
    _process(app)

    visible = "\n".join(
        (
            window._log_panel.text(),
            window._text_panel.text(),
            window._preview._status.text(),
        )
    )
    assert secret not in visible
    assert REDACTION in visible
