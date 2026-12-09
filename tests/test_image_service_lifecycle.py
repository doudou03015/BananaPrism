from __future__ import annotations

import base64
import json
from email import policy
from email.parser import BytesParser

import pytest
from PySide6.QtCore import (QByteArray, QBuffer, QCoreApplication, QEventLoop, QIODevice,
                            QObject, QTimer, QUrl, Signal)
from PySide6.QtGui import QColor, QImage
from PySide6.QtNetwork import QNetworkAccessManager, QNetworkReply, QNetworkRequest

from banana_prism.i18n import user_error_text
from banana_prism.models import JobState
from banana_prism.services.api_client import ApiClient
from banana_prism.services.image_service import ImageService, TerminalState


def png_bytes() -> bytes:
    image = QImage(2, 2, QImage.Format.Format_ARGB32)
    image.fill(QColor("#f5d547"))
    target = QByteArray()
    buffer = QBuffer(target)
    assert buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    assert image.save(buffer, "PNG")
    return bytes(target)


class FakeReply(QObject):
    readyRead = Signal()
    finished = Signal()
    uploadProgress = Signal(int, int)
    downloadProgress = Signal(int, int)
    metaDataChanged = Signal()
    sslErrors = Signal(object)

    def __init__(self) -> None:
        super().__init__()
        self._body = bytearray()
        self._attributes = {}
        self._headers = {}
        self._error = QNetworkReply.NetworkError.NoError
        self._error_string = "fake network error"
        self.aborted = False

    def readAll(self):
        value = bytes(self._body)
        self._body.clear()
        return QByteArray(value)

    def attribute(self, key):
        return self._attributes.get(key)

    def rawHeader(self, name: str):
        # PySide6 6.11 requires a string for QNetworkReply.rawHeader.
        assert isinstance(name, str)
        return QByteArray(self._headers.get(name.lower().encode("ascii"), b""))

    def error(self):
        return self._error

    def errorString(self):
        return self._error_string

    def abort(self):
        self.aborted = True
        self.finished.emit()

    def deliver(
        self,
        body: bytes,
        *,
        status: int = 200,
        headers=None,
        redirect=None,
        error=QNetworkReply.NetworkError.NoError,
        error_string: str = "fake network error",
        ssl_errors=None,
    ):
        self._body.extend(body)
        self._attributes[QNetworkRequest.Attribute.HttpStatusCodeAttribute] = status
        self._error = error
        self._error_string = error_string
        if redirect is not None:
            self._attributes[QNetworkRequest.Attribute.RedirectionTargetAttribute] = QUrl(redirect)
        for key, value in (headers or {}).items():
            self._headers[key.lower().encode("ascii")] = value.encode("ascii")
        self.metaDataChanged.emit()
        if ssl_errors is not None:
            self.sslErrors.emit(ssl_errors)
        self.readyRead.emit()
        self.finished.emit()


class FakeManager(QObject):
    def __init__(self) -> None:
        super().__init__()
        self.posts = []
        self.gets = []

    def post(self, request, body):
        reply = FakeReply()
        self.posts.append((request, bytes(body), reply))
        return reply

    def get(self, request):
        reply = FakeReply()
        self.gets.append((request, reply))
        return reply


def app() -> QCoreApplication:
    return QCoreApplication.instance() or QCoreApplication([])


def request(provider: str = "openrouter"):
    return ApiClient.build_generation_request(
        provider=provider,
        api_key="test-key",
        model_id="google/gemini-3.1-flash-image" if provider == "openrouter" else "gemini-3.1-flash-image",
        prompt="test",
        image_size="1K",
        aspect_ratio="1:1",
    )


def start_openrouter_4k_edit(service: ImageService):
    raw = png_bytes()
    return service.start_edit(
        provider="openrouter",
        api_key="test-key",
        model_id="google/gemini-3.1-flash-image",
        edit_prompt="change only the marked area",
        original_image=raw,
        annotated_image=raw,
        image_size="4K",
        aspect_ratio="1:1",
    )


def test_openrouter_4k_edit_has_long_deadline_but_other_requests_keep_timeout() -> None:
    app()
    manager = FakeManager()
    service = ImageService(
        network_manager=manager,
        request_timeout_ms=300_000,
        openrouter_4k_edit_timeout_ms=900_000,
    )

    edit = start_openrouter_4k_edit(service)
    assert edit.accepted
    edit_request = manager.posts[-1][0]
    assert edit_request.transferTimeout() == 900_000
    assert service._timeout.interval() == 900_000
    assert service._deadline.isActive()
    assert service._deadline.interval() == 900_000
    service.cancel(edit.job_id)

    ordinary = service.start(request())
    assert ordinary.accepted
    ordinary_request = manager.posts[-1][0]
    assert ordinary_request.transferTimeout() == 300_000
    assert service._timeout.interval() == 300_000
    assert service._deadline.isActive()
    assert service._deadline.interval() == 300_000
    service.cancel(ordinary.job_id)

    # A 4K generation uses the Images API too, but only edits carry large input
    # references and receive the extended deadline.
    generation = service.start_generation(
        provider="openrouter",
        api_key="test-key",
        model_id="google/gemini-3.1-flash-image",
        prompt="test",
        image_size="4K",
        aspect_ratio="1:1",
    )
    assert generation.accepted
    assert manager.posts[-1][0].transferTimeout() == 300_000
    assert service._deadline.isActive()
    assert service._deadline.interval() == 300_000
    service.cancel(generation.job_id)


def test_upload_progress_refreshes_timeout_and_reports_all_transport_stages() -> None:
    app()
    manager = FakeManager()
    service = ImageService(
        network_manager=manager,
        request_timeout_ms=300,
        openrouter_4k_edit_timeout_ms=900,
    )
    detailed = []
    compatible = []
    service.progress_stage.connect(
        lambda job, stage, current, total: detailed.append(
            (job, stage, current, total)
        )
    )
    service.progress.connect(
        lambda job, current, total: compatible.append((job, current, total))
    )

    started = start_openrouter_4k_edit(service)
    reply = manager.posts[-1][2]
    body_size = len(manager.posts[-1][1])
    assert detailed[0] == (started.job_id, "uploading", 0, body_size)

    # Simulate the old 300 ms timer being close to expiry. Real upload activity
    # must refresh it with the extended edit timeout, not retain the stale value.
    service._timeout.start(300)
    reply.uploadProgress.emit(body_size // 2, body_size)
    assert service._timeout.interval() == 900
    assert detailed[-1] == (
        started.job_id,
        "uploading",
        body_size // 2,
        body_size,
    )
    assert compatible == []

    # Duplicate/no-growth progress events must not refresh the inactivity timer.
    service._timeout.start(25)
    reply.uploadProgress.emit(body_size // 2, body_size)
    assert service._timeout.interval() == 25

    reply.uploadProgress.emit(body_size, body_size)
    assert detailed[-2] == (started.job_id, "uploading", body_size, body_size)
    assert detailed[-1] == (started.job_id, "generating", 0, -1)

    reply.downloadProgress.emit(4096, 8192)
    assert detailed[-1] == (started.job_id, "downloading", 4096, 8192)
    assert compatible[-1] == (started.job_id, 4096, 8192)
    service.cancel(started.job_id)


def test_long_edit_deadline_and_late_reply_still_emit_one_terminal() -> None:
    app()
    manager = FakeManager()
    service = ImageService(
        network_manager=manager,
        request_timeout_ms=300,
        openrouter_4k_edit_timeout_ms=900,
    )
    terminals = []
    errors = []
    service.terminal.connect(lambda job, state: terminals.append((job, state)))
    service.error.connect(lambda job, message: errors.append((job, message)))

    started = start_openrouter_4k_edit(service)
    reply = manager.posts[-1][2]
    service._on_deadline()

    assert terminals == [(started.job_id, TerminalState.ERROR)]
    assert len(errors) == 1
    assert '"timeout_ms":900' in errors[0][1]
    assert service.state is JobState.IDLE

    reply.deliver(b"{}")
    assert terminals == [(started.job_id, TerminalState.ERROR)]
    assert len(errors) == 1


def test_cancel_from_initial_upload_stage_does_not_post_a_zombie_request() -> None:
    app()
    manager = FakeManager()
    service = ImageService(network_manager=manager)
    terminals = []
    service.progress_stage.connect(
        lambda job, stage, current, total: service.cancel(job)
        if stage == "uploading"
        else None
    )
    service.terminal.connect(lambda job, state: terminals.append((job, state)))

    started = start_openrouter_4k_edit(service)

    assert started.accepted
    assert manager.posts == []
    assert terminals == [(started.job_id, TerminalState.CANCELLED)]
    assert service.state is JobState.IDLE


def test_start_busy_cancel_and_late_reply_are_exactly_once() -> None:
    app()
    manager = FakeManager()
    service = ImageService(network_manager=manager)
    terminals = []
    cancelled = []
    errors = []
    service.terminal.connect(lambda job, state: terminals.append((job, state)))
    service.cancelled.connect(cancelled.append)
    service.error.connect(lambda job, message: errors.append((job, message)))

    first = service.start(request())
    second = service.start(request())
    assert first.accepted and first.job_id
    assert not second.accepted and second.reason == "busy"
    assert second.job_id == first.job_id
    assert service.state is JobState.RUNNING
    reply = manager.posts[0][2]
    assert service.cancel(first.job_id)
    assert service.state is JobState.IDLE
    assert cancelled == [first.job_id]
    assert terminals == [(first.job_id, TerminalState.CANCELLED)]

    # A queued Qt signal from an aborted reply cannot create a second terminal.
    reply.deliver(b"{}")
    assert terminals == [(first.job_id, TerminalState.CANCELLED)]
    assert not errors


def test_cancel_from_started_signal_never_posts_a_zombie_request() -> None:
    app()
    manager = FakeManager()
    service = ImageService(network_manager=manager)
    terminal = []
    service.started.connect(lambda job_id: service.cancel(job_id))
    service.terminal.connect(lambda job_id, state: terminal.append((job_id, state)))
    result = service.start(request())
    assert result.accepted
    assert manager.posts == []
    assert terminal == [(result.job_id, TerminalState.CANCELLED)]
    assert service.state is JobState.IDLE


def test_timeout_and_cancel_both_allow_an_immediate_restart() -> None:
    app()
    manager = FakeManager()
    service = ImageService(network_manager=manager)
    errors = []
    terminals = []
    service.error.connect(lambda job, message: errors.append((job, message)))
    service.terminal.connect(lambda job, state: terminals.append((job, state)))

    timed_out = service.start(request())
    service._on_timeout()
    assert errors[0][0] == timed_out.job_id
    assert user_error_text(errors[0][1]) == (
        "OpenRouter 请求超时（300 秒），请稍后重试或检查代理与网络稳定性。"
    )
    assert terminals == [(timed_out.job_id, TerminalState.ERROR)]
    assert service.state is JobState.IDLE

    cancelled = service.start(request())
    assert cancelled.accepted and cancelled.job_id != timed_out.job_id
    assert service.cancel(cancelled.job_id)
    restarted = service.start(request())
    assert restarted.accepted and restarted.job_id not in {
        timed_out.job_id,
        cancelled.job_id,
    }
    service.cancel(restarted.job_id)


def test_inline_success_and_start_next_from_terminal_handler() -> None:
    app()
    manager = FakeManager()
    service = ImageService(network_manager=manager)
    raw = png_bytes()
    response = {
        "choices": [
            {
                "message": {
                    "content": "caption",
                    "images": [{"image_url": {"url": "data:image/png;base64," + base64.b64encode(raw).decode("ascii")}}],
                }
            }
        ]
    }
    next_results = []
    received = []

    def on_success(job_id, result):
        received.append((job_id, result))
        next_results.append(service.start(request()))

    service.success.connect(on_success)
    first = service.start(request())
    manager.posts[0][2].deliver(json.dumps(response).encode())
    assert received[0][0] == first.job_id
    assert received[0][1].image.data == raw
    assert next_results[0].accepted
    assert service.current_job_id == next_results[0].job_id
    assert service.state is JobState.RUNNING
    service.cancel()


def test_text_only_and_http_error_terminal_paths() -> None:
    app()
    manager = FakeManager()
    service = ImageService(network_manager=manager)
    text_events = []
    error_events = []
    service.text_only.connect(lambda job, text: text_events.append((job, text)))
    service.error.connect(lambda job, text: error_events.append((job, text)))

    first = service.start(request())
    manager.posts[-1][2].deliver(
        b'{"choices":[{"message":{"content":"explanation only"}}]}'
    )
    assert text_events == [(first.job_id, "explanation only")]

    second = service.start(request())
    manager.posts[-1][2].deliver(
        b'{"error":{"message":"rejected"}}',
        status=429,
        error=QNetworkReply.NetworkError.ContentAccessDenied,
    )
    assert error_events and error_events[-1][0] == second.job_id
    assert user_error_text(error_events[-1][1]) == "OpenRouter 返回 HTTP 429：rejected"


@pytest.mark.parametrize(
    ("network_error", "error_string", "expected"),
    [
        (
            QNetworkReply.NetworkError.HostNotFoundError,
            "Host openrouter.ai not found",
            "OpenRouter DNS 解析失败",
        ),
        (
            QNetworkReply.NetworkError.SslHandshakeFailedError,
            "SSL handshake failed",
            "OpenRouter TLS/SSL 握手失败",
        ),
        (
            QNetworkReply.NetworkError.TimeoutError,
            "Connection timed out",
            "OpenRouter 请求超时",
        ),
        (
            QNetworkReply.NetworkError.ConnectionRefusedError,
            "Connection refused",
            "OpenRouter 连接被拒绝",
        ),
        (
            QNetworkReply.NetworkError.RemoteHostClosedError,
            "Remote host closed the connection",
            "OpenRouter 连接中断",
        ),
    ],
)
def test_network_errors_keep_provider_and_actionable_category(
    network_error, error_string: str, expected: str
) -> None:
    app()
    manager = FakeManager()
    service = ImageService(network_manager=manager)
    errors = []
    service.error.connect(lambda job, message: errors.append((job, message)))

    started = service.start(request())
    manager.posts[-1][2].deliver(
        b"",
        status=0,
        error=network_error,
        error_string=error_string,
    )

    assert errors[0][0] == started.job_id
    display = user_error_text(errors[0][1])
    assert expected in display
    assert error_string in display or network_error == QNetworkReply.NetworkError.TimeoutError


def test_ssl_signal_detail_and_http_error_body_are_sanitized() -> None:
    class FakeSslError:
        def errorString(self) -> str:
            return "certificate expired for api.openrouter.test"

    app()
    manager = FakeManager()
    service = ImageService(network_manager=manager)
    errors = []
    service.error.connect(lambda job, message: errors.append(message))

    service.start(request())
    manager.posts[-1][2].deliver(
        b"",
        status=0,
        error=QNetworkReply.NetworkError.SslHandshakeFailedError,
        error_string="generic TLS failure",
        ssl_errors=[FakeSslError()],
    )
    assert "certificate expired" in user_error_text(errors[-1])

    service.start(request())
    manager.posts[-1][2].deliver(
        b'{"error":{"message":"quota denied; echoed test-key\\r\\nretry"}}',
        status=402,
        error=QNetworkReply.NetworkError.ContentAccessDenied,
    )
    display = user_error_text(errors[-1])
    assert display.startswith("OpenRouter 返回 HTTP 402：quota denied")
    assert "test-key" not in errors[-1]
    assert "[REDACTED]" in display
    assert "\n" not in display and "\r" not in display


def test_remote_download_is_pinned_and_private_redirect_is_rejected() -> None:
    app()
    manager = FakeManager()
    lookups = []

    def public_lookup(host, callback):
        lookups.append(host)
        callback(["93.184.216.34"])

    service = ImageService(network_manager=manager, host_lookup=public_lookup)
    errors = []
    service.error.connect(lambda job, text: errors.append((job, text)))
    first = service.start(request())
    response = {
        "choices": [
            {
                "message": {
                    "images": [{"image_url": {"url": "https://cdn.example.test/a.png"}}]
                }
            }
        ]
    }
    manager.posts[0][2].deliver(json.dumps(response).encode())
    assert lookups == ["cdn.example.test"]
    assert manager.gets[0][0].url().host() == "93.184.216.34"
    manager.gets[0][1].deliver(
        b"", status=302, redirect="https://127.0.0.1/private.png"
    )
    assert errors and errors[-1][0] == first.job_id
    assert "non-public" in errors[-1][1]


def test_remote_download_validates_content_type_and_image() -> None:
    app()
    manager = FakeManager()
    service = ImageService(
        network_manager=manager,
        host_lookup=lambda host, callback: callback(["93.184.216.34"]),
    )
    successes = []
    service.success.connect(lambda job, result: successes.append((job, result)))
    started = service.start(request())
    response = {
        "choices": [
            {"message": {"images": [{"url": "https://cdn.example.test/a.png"}]}}
        ]
    }
    manager.posts[0][2].deliver(json.dumps(response).encode())
    raw = png_bytes()
    manager.gets[0][1].deliver(
        raw,
        headers={"Content-Type": "image/png", "Content-Length": str(len(raw))},
    )
    assert successes[0][0] == started.job_id
    assert successes[0][1].image.data == raw
    assert service.state is JobState.IDLE


_CONTENT = "https://aihubmix.com/ai/v1/images/task_a/content/result_b"


def media_request(api_url=None):
    return ApiClient.build_generation_request(
        provider="aihubmix", api_key="test-key", model_id="gemini-nano-banana-2.1",
        prompt="test", image_size="2K", aspect_ratio="1:1", api_url=api_url,
    )


def media_output(content_url):
    return json.dumps({"id": "task_a", "object": "image", "status": "completed",
                       "output": [{"type": "file", "content_url": content_url}]}).encode()


@pytest.mark.parametrize("api_url,content_url,authorized", [
    (None, _CONTENT, True),
    (None, _CONTENT.replace("aihubmix.com/", "AIHUBMIX.com:443/"), True),
    (None, _CONTENT.replace("task_a", "task_other"), False),
    (None, _CONTENT.replace("aihubmix.com", "assets.aihubmix.com"), False),
    (None, _CONTENT.replace("aihubmix.com", "aihubmix.com.other.test"), False),
    (None, _CONTENT.replace("aihubmix.com", "aihubmix.com:444"), False),
    (None, _CONTENT.replace("/images/", "/tasks/"), False),
    (None, _CONTENT + "?destination=elsewhere", False),
    (None, _CONTENT + "/", False),
    (None, _CONTENT.replace("result_b", "../result_b"), False),
    (None, _CONTENT.replace("result_b", "%2e%2e%2fprivate"), False),
    ("https://gateway.example.test:444/chat", _CONTENT, False),
    ("https://gateway.example.test:444/chat", _CONTENT.replace("aihubmix.com", "gateway.example.test:444"), False),
])
def test_media_bearer_is_scoped_to_official_post_origin_and_task(api_url, content_url, authorized):
    app()
    manager = FakeManager()
    service = ImageService(network_manager=manager, host_lookup=lambda host, done: done(["93.184.216.34"]))
    successes = []
    service.success.connect(lambda job, result: successes.append(result))
    service.start(media_request(api_url))
    post, _, reply = manager.posts[0]
    if api_url:
        assert post.url().toString() == "https://gateway.example.test:444/ai/v1/images/generations"
    else:
        assert post.url().toString() == "https://aihubmix.com/ai/v1/images/generations"
    assert bytes(post.rawHeader("Authorization")) == b"Bearer test-key"
    reply.deliver(media_output(content_url))
    get, content_reply = manager.gets[0]
    assert bytes(get.rawHeader("Authorization")) == (b"Bearer test-key" if authorized else b"")
    assert not get.hasRawHeader("x-goog-api-key")
    assert get.url().host() == "93.184.216.34"
    assert get.attribute(QNetworkRequest.Attribute.Http2AllowedAttribute) is False
    assert get.attribute(QNetworkRequest.Attribute.AuthenticationReuseAttribute) == QNetworkRequest.LoadControl.Manual.value
    assert get.peerVerifyName() == QUrl(content_url).host().lower()
    content_reply.deliver(png_bytes(), headers={"Content-Type": "image/png"})
    assert len(successes) == 1 and successes[0].image.data == png_bytes()


def test_real_qt_reply_reads_headers_and_completes_media_download_offline():
    app()
    image = png_bytes()

    class DataTransport(QNetworkAccessManager):
        """Only data: URLs reach Qt; emulate the HTTP status that data: lacks."""
        def actual_reply(self, mime: str, content: bytes):
            encoded = base64.b64encode(content).decode("ascii")
            local = QNetworkRequest(QUrl(f"data:{mime};base64,{encoded}"))
            reply = super().get(local)
            reply.setAttribute(QNetworkRequest.Attribute.HttpStatusCodeAttribute, 200)
            return reply

        def post(self, request, body):
            self.post_request = request
            return self.actual_reply("application/json", media_output(_CONTENT))

        def get(self, request):
            self.get_request = request
            return self.actual_reply("image/png", image)

    manager = DataTransport()
    service = ImageService(network_manager=manager, host_lookup=lambda host, done: done(["93.184.216.34"]))
    loop = QEventLoop()
    timeout = QTimer()
    timeout.setSingleShot(True)
    timeout.timeout.connect(loop.quit)
    results = []
    service.success.connect(lambda job, result: results.append(result))
    service.terminal.connect(lambda job, state: loop.quit())
    timeout.start(3000)
    assert service.start(media_request()).accepted
    loop.exec()
    timeout.stop()
    assert len(results) == 1 and results[0].image.data == image
    assert manager.post_request.url().host() == "aihubmix.com"
    assert manager.get_request.url().host() == "93.184.216.34"
    assert manager.get_request.rawHeader("Host") == b"aihubmix.com"
    assert manager.get_request.rawHeader("Authorization") == b"Bearer test-key"


def test_media_content_redirect_rechecks_each_hop_and_never_reinstates_bearer():
    app()
    manager = FakeManager()
    lookups = []

    def lookup(host, callback):
        lookups.append(host)
        callback(["93.184.216.34"])

    service = ImageService(network_manager=manager, host_lookup=lookup)
    terminals = []
    service.terminal.connect(lambda job, state: terminals.append(state))
    service.start(media_request())
    manager.posts[0][2].deliver(media_output(_CONTENT))
    manager.gets[-1][1].deliver(b"", status=307, redirect="result_c")
    assert bytes(manager.gets[-1][0].rawHeader("Authorization")) == b"Bearer test-key"
    manager.gets[-1][1].deliver(b"", status=302, redirect="https://cdn.example.test/file")
    assert not manager.gets[-1][0].hasRawHeader("Authorization")
    manager.gets[-1][1].deliver(b"", status=302, redirect=_CONTENT)
    assert not manager.gets[-1][0].hasRawHeader("Authorization")
    manager.gets[-1][1].deliver(b"", status=302, redirect="http://aihubmix.com/file")
    assert lookups == ["aihubmix.com", "aihubmix.com", "cdn.example.test", "aihubmix.com"]
    assert len(manager.posts) == 1 and len(manager.gets) == 4
    assert terminals == [TerminalState.ERROR]


@pytest.mark.parametrize("mode", ["length", "chunk", "pixels", "mime", "private_dns"])
def test_media_content_cannot_bypass_remote_limits_or_dns_validation(mode):
    app()
    manager = FakeManager()
    ip = "10.0.0.1" if mode == "private_dns" else "93.184.216.34"
    service = ImageService(network_manager=manager, host_lookup=lambda host, done: done([ip]),
                           max_response_bytes=512, max_image_pixels=1 if mode == "pixels" else 4)
    terminals = []
    service.terminal.connect(lambda job, state: terminals.append(state))
    service.start(media_request())
    manager.posts[0][2].deliver(media_output(_CONTENT))
    if mode == "private_dns":
        assert not manager.gets
    else:
        headers = {"Content-Type": "image/jpeg" if mode == "mime" else "image/png"}
        if mode == "length":
            headers["Content-Length"] = "513"
        manager.gets[0][1].deliver(b"x" * 513 if mode == "chunk" else png_bytes(), headers=headers)
    assert terminals == [TerminalState.ERROR]
    assert len(manager.posts) == 1


@pytest.mark.parametrize("status,code,category", [
    (403, "async_not_enabled", "async_not_enabled"), (403, "permission_denied", "http"),
    (401, "async_not_enabled", "http"), (307, None, "http"),
])
def test_media_permission_error_and_post_redirect_never_replay(status, code, category):
    app()
    manager = FakeManager()
    service = ImageService(network_manager=manager)
    errors = []
    service.error.connect(lambda job, message: errors.append(message))
    service.start(media_request())
    request, _, reply = manager.posts[0]
    assert request.attribute(QNetworkRequest.Attribute.RedirectPolicyAttribute) == QNetworkRequest.RedirectPolicy.ManualRedirectPolicy
    reply.deliver(json.dumps({"error": {"message": "test-key async_not_enabled", "code": code}}).encode(),
                  status=status, redirect="https://other.example.test/collect" if status == 307 else None)
    assert len(errors) == len(manager.posts) == 1 and not manager.gets
    assert "test-key" not in errors[0]
    diagnostic = json.loads(errors[0].removeprefix("BANANAPRISM_API_ERROR:"))
    assert diagnostic["category"] == category and diagnostic["status"] == status
    if code == "async_not_enabled" and status == 403:
        assert "https://console.aihubmix.com/async-tasks" in user_error_text(errors[0])
        assert "detail" not in diagnostic


@pytest.mark.parametrize("route", ["openrouter", "aihubmix-native", "media-download"])
def test_no_media_account_advice_or_replay_on_other_403s(route):
    app()
    manager = FakeManager()
    service = ImageService(network_manager=manager, host_lookup=lambda host, done: done(["93.184.216.34"]))
    errors = []
    service.error.connect(lambda job, message: errors.append(user_error_text(message)))
    if route == "media-download":
        service.start(media_request())
        manager.posts[0][2].deliver(media_output(_CONTENT))
        reply = manager.gets[0][1]
    else:
        service.start(request("aihubmix" if route == "aihubmix-native" else "openrouter"))
        reply = manager.posts[0][2]
    reply.deliver(b'{"error":{"code":"async_not_enabled"}}', status=403)
    assert len(errors) == 1 and "403" in errors[0] and "async-tasks" not in errors[0]
    assert len(manager.posts) == 1 and len(manager.gets) == int(route == "media-download")


_OPENAI_KEY = "synthetic-openai-lifecycle-key"
_OPENAI_PROMPT = "private-offline-prompt: paint a prism"
_OPENAI_IMAGES = "https://api.openai.com/v1/images"


@pytest.fixture
def openai_transport():
    app()
    manager = FakeManager()
    lookups = []

    def fake_lookup(host, done):
        lookups.append(host)
        done(["93.184.216.34"])

    service = ImageService(network_manager=manager, host_lookup=fake_lookup)
    yield service, manager, lookups
    service.close()


def start_openai(service: ImageService, operation: str, **overrides):
    kwargs = dict(
        provider="openai", api_key=_OPENAI_KEY, model_id="gpt-image-2.6-flare",
        image_size="1K", aspect_ratio="1:1",
    )
    kwargs.update(overrides)
    if operation == "generations":
        return service.start_generation(**kwargs, prompt=_OPENAI_PROMPT)
    mask = QImage(2, 2, QImage.Format.Format_Grayscale8)
    mask.fill(0)
    mask.setPixelColor(1, 0, QColor("white"))
    target = QByteArray()
    buffer = QBuffer(target)
    assert buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    assert mask.save(buffer, "PNG")
    return service.start_edit(
        **kwargs, edit_prompt=_OPENAI_PROMPT, original_image=png_bytes(),
        selection_mask=bytes(target),
    )


def openai_output(raw: bytes) -> bytes:
    return json.dumps({
        "data": [{"b64_json": base64.b64encode(raw).decode("ascii")}],
        "usage": {"input_tokens": 9, "output_tokens": 27},
    }).encode("utf-8")


@pytest.mark.parametrize("operation", ["generations", "edits"])
def test_openai_service_posts_once_and_delivers_image_and_usage(openai_transport, operation):
    service, manager, lookups = openai_transport
    successes = []
    terminals = []
    service.success.connect(lambda job, result: successes.append((job, result)))
    service.terminal.connect(lambda job, state: terminals.append((job, state)))

    started = start_openai(
        service, operation, image_size="custom", aspect_ratio="97:65",
        custom_dimensions=(1552, 1040), quality="xhigh", complexity="low",
    )
    assert started.accepted and started.job_id
    (request, body, reply), = manager.posts
    assert request.url().toString() == f"{_OPENAI_IMAGES}/{operation}"
    assert bytes(request.rawHeader("Authorization")) == f"Bearer {_OPENAI_KEY}".encode("ascii")
    content_type = bytes(request.rawHeader("Content-Type"))
    if operation == "generations":
        assert content_type.split(b";", 1)[0] == b"application/json"
        fields = json.loads(body)
    else:
        assert content_type.split(b";", 1)[0] == b"multipart/form-data"
        multipart = BytesParser(policy=policy.default).parsebytes(
            b"MIME-Version: 1.0\r\nContent-Type: " + content_type + b"\r\n\r\n" + body,
        )
        assert multipart.is_multipart() and not multipart.defects
        fields = {
            part.get_param("name", header="Content-Disposition"): part.get_payload(decode=True).decode("utf-8")
            for part in multipart.iter_parts()
            if part.get_filename() is None
        }
    assert (fields["size"], fields["quality"], fields["complexity"]) == ("1552x1040", "xhigh", "low")

    raw = png_bytes()
    reply.deliver(openai_output(raw))

    (job, result), = successes
    assert job == started.job_id and result.image.data == raw
    assert (result.image.width, result.image.height) == (2, 2)
    assert (result.input_tokens, result.output_tokens) == (9, 27)
    assert terminals == [(started.job_id, TerminalState.SUCCESS)]
    assert service.state is JobState.IDLE
    assert len(manager.posts) == 1 and not manager.gets and not lookups


def test_openai_service_cancel_aborts_edit_and_ignores_late_success(openai_transport):
    service, manager, lookups = openai_transport
    terminals = []
    service.terminal.connect(lambda job, state: terminals.append((job, state)))

    started = start_openai(service, "edits")
    assert started.accepted and started.job_id
    (_, _, reply), = manager.posts
    assert service.cancel(started.job_id)
    assert reply.aborted
    reply.deliver(openai_output(png_bytes()))

    assert terminals == [(started.job_id, TerminalState.CANCELLED)]
    assert service.state is JobState.IDLE
    assert len(manager.posts) == 1 and not manager.gets and not lookups


@pytest.mark.parametrize("target", [f"{_OPENAI_IMAGES}/edits", "https://redirect.example.test/collect"])
def test_openai_service_never_follows_or_replays_a_post_redirect(openai_transport, target):
    service, manager, lookups = openai_transport
    terminals = []
    service.terminal.connect(lambda job, state: terminals.append((job, state)))

    started = start_openai(service, "generations")
    assert started.accepted and started.job_id
    (request, _, reply), = manager.posts
    assert request.attribute(QNetworkRequest.Attribute.RedirectPolicyAttribute) == (
        QNetworkRequest.RedirectPolicy.ManualRedirectPolicy
    )
    reply.deliver(b"{}", status=307, redirect=target)
    QCoreApplication.processEvents()

    assert terminals == [(started.job_id, TerminalState.ERROR)]
    assert service.state is JobState.IDLE
    assert len(manager.posts) == 1 and not manager.gets and not lookups


def test_openai_service_does_not_fetch_a_url_only_result(openai_transport):
    service, manager, lookups = openai_transport
    terminals = []
    service.terminal.connect(lambda job, state: terminals.append((job, state)))

    started = start_openai(service, "generations")
    assert started.accepted and started.job_id
    (_, _, reply), = manager.posts
    reply.deliver(b'{"data":[{"url":"https://cdn.example.test/output.png"}]}')

    assert terminals == [(started.job_id, TerminalState.ERROR)]
    assert service.state is JobState.IDLE
    assert len(manager.posts) == 1 and not manager.gets and not lookups


@pytest.mark.parametrize("status", [429, 503])
def test_openai_service_http_errors_do_not_echo_secrets_or_retry(openai_transport, status):
    service, manager, lookups = openai_transport
    errors = []
    terminals = []
    service.error.connect(lambda job, message: errors.append((job, message)))
    service.terminal.connect(lambda job, state: terminals.append((job, state)))

    started = start_openai(service, "edits")
    assert started.accepted and started.job_id
    (_, _, reply), = manager.posts
    source = base64.b64encode(png_bytes()).decode("ascii")
    echo = f"Bearer {_OPENAI_KEY}\r\n{_OPENAI_PROMPT}\x00{source}"
    reply.deliver(
        json.dumps({"error": {"message": echo}}).encode("utf-8"),
        status=status, error=QNetworkReply.NetworkError.ContentAccessDenied,
        error_string=echo,
    )
    QCoreApplication.processEvents()

    (job, message), = errors
    assert job == started.job_id
    diagnostic = json.loads(message.removeprefix("BANANAPRISM_API_ERROR:"))
    assert diagnostic["provider"] == "openai"
    assert diagnostic["category"] == "http" and diagnostic["status"] == status
    display = user_error_text(message)
    assert f"HTTP {status}" in display
    for secret in (_OPENAI_KEY, _OPENAI_PROMPT, source):
        assert secret not in message and secret not in display
    assert "\r" not in display and "\n" not in display and "\x00" not in display
    assert terminals == [(started.job_id, TerminalState.ERROR)]
    assert service.state is JobState.IDLE
    assert len(manager.posts) == 1 and not manager.gets and not lookups
