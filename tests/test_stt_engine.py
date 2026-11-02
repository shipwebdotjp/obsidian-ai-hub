"""Speech-to-text engine: lazy load, idle unload, and the remote contract."""

import sys
import threading
import types
from pathlib import Path

import httpx
import pytest

from obsidian_ai_hub.stt import engine
from obsidian_ai_hub.utils import config


class FakeModel:
    def __init__(self, text: str = "こんにちは", segments=None) -> None:
        self.text = text
        self.segments = segments
        self.calls: list[dict] = []

    def transcribe(
        self, path, language=None, verbose=None, initial_prompt=None, **options
    ):
        self.calls.append(
            {
                "path": path,
                "language": language,
                "verbose": verbose,
                "initial_prompt": initial_prompt,
                "options": options,
            }
        )
        result = {"text": f"  {self.text}  "}
        if self.segments is not None:
            result["segments"] = self.segments
        return result


def _install_whisper(monkeypatch, load_model):
    module = types.ModuleType("whisper")
    module.load_model = load_model
    monkeypatch.setitem(sys.modules, "whisper", module)


def _local(**overrides) -> engine.LocalWhisperTranscriber:
    values = {"model_name": "medium", "device": "mps", "language": "ja"}
    values.update(overrides)
    return engine.LocalWhisperTranscriber(**values)


def test_local_whisper_loads_once_and_reuses(monkeypatch):
    model = FakeModel()
    loads: list[tuple] = []

    def load_model(name, device=None):
        loads.append((name, device))
        return model

    _install_whisper(monkeypatch, load_model)
    transcriber = _local()

    assert transcriber.transcribe(Path("a.wav"), "audio/wav") == "こんにちは"
    assert transcriber.transcribe(Path("b.wav"), "audio/wav") == "こんにちは"

    assert loads == [("medium", "mps")]
    assert [call["language"] for call in model.calls] == ["ja", "ja"]


def test_local_whisper_forwards_the_prompt(monkeypatch):
    model = FakeModel()
    _install_whisper(monkeypatch, lambda name, device=None: model)
    transcriber = _local()

    transcriber.transcribe(Path("a.wav"), "audio/wav", prompt="前の文")

    assert model.calls[0]["initial_prompt"] == "前の文"


def test_local_whisper_disables_previous_text_conditioning(monkeypatch):
    model = FakeModel()
    _install_whisper(monkeypatch, lambda name, device=None: model)
    transcriber = _local()

    transcriber.transcribe(Path("a.wav"), "audio/wav")

    options = model.calls[0]["options"]
    assert options["condition_on_previous_text"] is False
    assert options["no_speech_threshold"] == 0.6
    assert options["logprob_threshold"] == -1.0
    assert options["compression_ratio_threshold"] == 2.4


def _segment(text, *, no_speech=0.01, logprob=-0.2, compression=1.2):
    return {
        "text": text,
        "no_speech_prob": no_speech,
        "avg_logprob": logprob,
        "compression_ratio": compression,
    }


def test_hallucinated_outro_segment_is_dropped(monkeypatch):
    model = FakeModel(
        segments=[
            _segment("今日の会議は"),
            _segment(
                "ご視聴ありがとうございました",
                no_speech=0.91,
                logprob=-1.3,
                compression=2.9,
            ),
        ]
    )
    _install_whisper(monkeypatch, lambda name, device=None: model)

    assert _local().transcribe(Path("a.wav"), "audio/wav") == "今日の会議は"


def test_outro_phrase_spoken_in_context_is_kept(monkeypatch):
    model = FakeModel(
        segments=[
            _segment("動画の最後に"),
            _segment("ご視聴ありがとうございました"),
            _segment("と言ってください"),
        ]
    )
    _install_whisper(monkeypatch, lambda name, device=None: model)

    text = _local().transcribe(Path("a.wav"), "audio/wav")

    assert text == "動画の最後にご視聴ありがとうございましたと言ってください"


def test_low_confidence_silence_segment_is_dropped(monkeypatch):
    model = FakeModel(
        segments=[_segment("あ", no_speech=0.9, logprob=-1.4, compression=1.1)]
    )
    _install_whisper(monkeypatch, lambda name, device=None: model)

    assert _local().transcribe(Path("a.wav"), "audio/wav") == ""


def test_remote_whole_outro_transcript_is_dropped(tmp_path):
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"text": "ご視聴ありがとうございました。"})

    audio = tmp_path / "a.wav"
    audio.write_bytes(b"wav")
    transcriber = engine.OpenAICompatibleTranscriber(
        base_url="https://stt.example.com/v1",
        model="whisper-1",
        language="ja",
        transport=httpx.MockTransport(handler),
    )

    assert transcriber.transcribe(audio, "audio/wav") == ""


def test_local_whisper_accepts_cpu_device(monkeypatch):
    _install_whisper(monkeypatch, lambda name, device=None: FakeModel())
    transcriber = _local(device="cpu")
    assert transcriber.transcribe(Path("a.wav"), "audio/wav") == "こんにちは"


def test_local_whisper_rejects_unknown_device():
    with pytest.raises(engine.SttConfigError):
        _local(device="cuda")


def test_mps_failure_is_not_retried_on_cpu(monkeypatch):
    devices: list[str] = []

    def load_model(name, device=None):
        devices.append(device)
        raise RuntimeError("mps backend boom")

    _install_whisper(monkeypatch, load_model)
    transcriber = _local()

    with pytest.raises(engine.SttEngineError):
        transcriber.transcribe(Path("a.wav"), "audio/wav")

    assert devices == ["mps"]
    assert transcriber.loaded is False


def test_idle_unload_releases_the_model_after_the_threshold(monkeypatch):
    clock = [100.0]
    monkeypatch.setattr(engine.time, "monotonic", lambda: clock[0])
    _install_whisper(monkeypatch, lambda name, device=None: FakeModel())
    transcriber = _local()

    transcriber.transcribe(Path("a.wav"), "audio/wav")
    assert transcriber.loaded is True

    clock[0] += 10
    assert transcriber.unload_if_idle(900) is False
    assert transcriber.loaded is True

    clock[0] += 900
    assert transcriber.unload_if_idle(900) is True
    assert transcriber.loaded is False




def test_idle_unload_is_disabled_for_non_positive_threshold(monkeypatch):
    _install_whisper(monkeypatch, lambda name, device=None: FakeModel())
    transcriber = _local()
    transcriber.transcribe(Path("a.wav"), "audio/wav")
    assert transcriber.unload_if_idle(0) is False
    assert transcriber.loaded is True


def test_local_transcriber_is_a_process_singleton(monkeypatch):
    monkeypatch.setattr(config, "STT_PROVIDER", "local_whisper")
    engine.reset_local_transcriber()
    try:
        assert engine.build_transcriber() is engine.build_transcriber()
    finally:
        engine.reset_local_transcriber()


def test_unknown_provider_is_rejected(monkeypatch):
    monkeypatch.setattr(config, "STT_PROVIDER", "bogus")
    with pytest.raises(engine.SttConfigError):
        engine.build_transcriber()


def test_remote_transcriber_sends_multipart_with_bearer_token(tmp_path):
    seen: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        seen["auth"] = request.headers.get("authorization")
        seen["content_type"] = request.headers.get("content-type", "")
        seen["body"] = request.content
        return httpx.Response(200, json={"text": " こんにちは "})

    audio = tmp_path / "a.webm"
    audio.write_bytes(b"webm-audio-bytes")
    transcriber = engine.OpenAICompatibleTranscriber(
        base_url="https://stt.example.com/v1",
        model="whisper-1",
        language="ja",
        api_key="secret",
        transport=httpx.MockTransport(handler),
    )

    assert transcriber.transcribe(audio, "audio/webm") == "こんにちは"
    assert seen["url"] == "https://stt.example.com/v1/audio/transcriptions"
    assert seen["auth"] == "Bearer secret"
    assert "multipart/form-data" in seen["content_type"]
    assert b'name="model"' in seen["body"] and b"whisper-1" in seen["body"]
    assert b'name="language"' in seen["body"] and b"ja" in seen["body"]
    assert b'filename="audio.webm"' in seen["body"]
    assert b"webm-audio-bytes" in seen["body"]


def test_remote_transcriber_sends_the_prompt(tmp_path):
    seen: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["body"] = request.content
        return httpx.Response(200, json={"text": "ok"})

    audio = tmp_path / "a.wav"
    audio.write_bytes(b"wav")
    transcriber = engine.OpenAICompatibleTranscriber(
        base_url="https://stt.example.com/v1",
        model="whisper-1",
        language="ja",
        transport=httpx.MockTransport(handler),
    )

    transcriber.transcribe(audio, "audio/wav", prompt="前の文")

    assert b'name="prompt"' in seen["body"]
    assert "前の文".encode() in seen["body"]


def _speech_models(*options: str) -> dict:
    return {
        "object": "list",
        "data": [
            {
                "id": "Haas-ja-v1.0",
                "object": "model",
                "speech": {"options": [{"name": name} for name in options]},
            }
        ],
    }


@pytest.fixture(autouse=True)
def _clear_prompt_support_cache():
    engine.reset_prompt_support_cache()
    yield
    engine.reset_prompt_support_cache()


def test_remote_transcriber_omits_prompt_for_a_model_without_it(tmp_path):
    seen: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "GET":
            seen["probe"] = str(request.url)
            return httpx.Response(200, json=_speech_models("language", "keywords"))
        seen["body"] = request.content
        return httpx.Response(200, json={"text": "こんにちは"})

    audio = tmp_path / "a.wav"
    audio.write_bytes(b"wav")
    transcriber = engine.OpenAICompatibleTranscriber(
        base_url="https://speech.example.com/v1",
        model="Haas-ja-v1.0",
        language="ja",
        transport=httpx.MockTransport(handler),
    )

    assert transcriber.transcribe(audio, "audio/wav", prompt="前の文") == "こんにちは"
    assert seen["probe"] == "https://speech.example.com/v1/models"
    assert b'name="prompt"' not in seen["body"]


def test_remote_transcriber_sends_prompt_an_advertised_model_takes(tmp_path):
    seen: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "GET":
            return httpx.Response(200, json=_speech_models("language", "prompt"))
        seen["body"] = request.content
        return httpx.Response(200, json={"text": "ok"})

    audio = tmp_path / "a.wav"
    audio.write_bytes(b"wav")
    transcriber = engine.OpenAICompatibleTranscriber(
        base_url="https://speech-model.example.com/v1",
        model="Haas-ja-v1.0",
        language="ja",
        transport=httpx.MockTransport(handler),
    )

    transcriber.transcribe(audio, "audio/wav", prompt="前の文")

    assert b'name="prompt"' in seen["body"]


def test_remote_transcriber_sends_prompt_when_capabilities_are_unavailable(tmp_path):
    seen: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "GET":
            return httpx.Response(404)
        seen["body"] = request.content
        return httpx.Response(200, json={"text": "ok"})

    audio = tmp_path / "a.wav"
    audio.write_bytes(b"wav")
    transcriber = engine.OpenAICompatibleTranscriber(
        base_url="https://plain.example.com/v1",
        model="whisper-1",
        language="ja",
        transport=httpx.MockTransport(handler),
    )

    transcriber.transcribe(audio, "audio/wav", prompt="前の文")

    assert b'name="prompt"' in seen["body"]


def test_prompt_support_probe_runs_once_per_model(tmp_path):
    probes = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal probes
        if request.method == "GET":
            probes += 1
            return httpx.Response(200, json=_speech_models("language"))
        return httpx.Response(200, json={"text": "ok"})

    audio = tmp_path / "a.wav"
    audio.write_bytes(b"wav")
    for _ in range(2):
        transcriber = engine.OpenAICompatibleTranscriber(
            base_url="https://cached.example.com/v1",
            model="Haas-ja-v1.0",
            language="ja",
            transport=httpx.MockTransport(handler),
        )
        transcriber.transcribe(audio, "audio/wav", prompt="前の文")

    assert probes == 1


def test_remote_transcriber_omits_authorization_without_key(tmp_path):
    seen: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["auth"] = request.headers.get("authorization")
        return httpx.Response(200, json={"text": "ok"})

    audio = tmp_path / "a.wav"
    audio.write_bytes(b"wav")
    transcriber = engine.OpenAICompatibleTranscriber(
        base_url="http://127.0.0.1:8080/v1",
        model="whisper-1",
        language="ja",
        transport=httpx.MockTransport(handler),
    )
    assert transcriber.transcribe(audio, "audio/wav") == "ok"
    assert seen["auth"] is None


def test_remote_transcriber_does_not_follow_redirects(tmp_path):
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(307, headers={"Location": "https://evil.example.com/"})

    audio = tmp_path / "a.wav"
    audio.write_bytes(b"wav")
    transcriber = engine.OpenAICompatibleTranscriber(
        base_url="https://stt.example.com/v1",
        model="whisper-1",
        language="ja",
        transport=httpx.MockTransport(handler),
    )
    with pytest.raises(engine.SttEngineError):
        transcriber.transcribe(audio, "audio/wav")


def test_remote_transcriber_maps_timeout(tmp_path):
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectTimeout("slow")

    audio = tmp_path / "a.wav"
    audio.write_bytes(b"wav")
    transcriber = engine.OpenAICompatibleTranscriber(
        base_url="https://stt.example.com/v1",
        model="whisper-1",
        language="ja",
        transport=httpx.MockTransport(handler),
    )
    with pytest.raises(engine.SttEngineTimeout):
        transcriber.transcribe(audio, "audio/wav")


def test_remote_transcriber_rejects_invalid_json(tmp_path):
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text="not json")

    audio = tmp_path / "a.wav"
    audio.write_bytes(b"wav")
    transcriber = engine.OpenAICompatibleTranscriber(
        base_url="https://stt.example.com/v1",
        model="whisper-1",
        language="ja",
        transport=httpx.MockTransport(handler),
    )
    with pytest.raises(engine.SttEngineError):
        transcriber.transcribe(audio, "audio/wav")


@pytest.mark.parametrize(
    "raw",
    [
        "http://stt.example.com/v1",
        "ftp://stt.example.com/v1",
        "https://user:pass@stt.example.com/v1",
        "https://stt.example.com/v1?key=1",
        "not-a-url",
        "",
    ],
)
def test_unsafe_remote_base_urls_are_rejected(monkeypatch, raw):
    monkeypatch.setattr(config, "STT_PROVIDER", "openai_compatible")
    monkeypatch.setattr(config, "STT_BASE_URL", raw)
    with pytest.raises(engine.SttConfigError):
        engine.build_transcriber()


def test_loopback_http_base_url_is_allowed(monkeypatch):
    monkeypatch.setattr(config, "STT_PROVIDER", "openai_compatible")
    monkeypatch.setattr(config, "STT_BASE_URL", "http://127.0.0.1:8080/v1")
    transcriber = engine.build_transcriber()
    assert isinstance(transcriber, engine.OpenAICompatibleTranscriber)


def test_release_if_idle_is_a_noop_for_remote_providers(monkeypatch):
    monkeypatch.setattr(config, "STT_PROVIDER", "openai_compatible")
    assert engine.release_if_idle(0) is False


def test_idle_unload_skips_while_inference_holds_the_lock(monkeypatch):
    clock = [100.0]
    monkeypatch.setattr(engine.time, "monotonic", lambda: clock[0])
    _install_whisper(monkeypatch, lambda name, device=None: FakeModel())
    transcriber = _local()
    transcriber.transcribe(Path("a.wav"), "audio/wav")
    clock[0] += 10_000

    # Hold the lock from another thread: the reaper must skip without blocking
    # the event loop instead of unloading a model that is in use.
    started = threading.Event()
    finished = threading.Event()

    def hold_lock():
        with transcriber._lock:
            started.set()
            finished.wait(5)

    thread = threading.Thread(target=hold_lock)
    thread.start()
    assert started.wait(5)
    try:
        assert transcriber.unload_if_idle(900) is False
        assert transcriber.loaded is True
    finally:
        finished.set()
        thread.join(5)
