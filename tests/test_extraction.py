from __future__ import annotations

import pytest

from spec_extractor.extraction import GEMINI_API_VERSION, GeminiSpecExtractor


def test_client_pins_the_json_schema_capable_api_version(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: dict[str, object] = {}

    def fake_client(**kwargs: object) -> object:
        captured.update(kwargs)
        return object()

    monkeypatch.setattr("google.genai.Client", fake_client)

    GeminiSpecExtractor(api_key="test-key")

    assert GEMINI_API_VERSION == "v1beta"
    assert captured["http_options"].api_version == "v1beta"  # type: ignore[attr-defined]


class FakeAPIError(Exception):
    def __init__(self, code: int) -> None:
        super().__init__(f"{code} UNAVAILABLE")
        self.code = code
        self.status = "UNAVAILABLE"


def _extractor(monkeypatch: pytest.MonkeyPatch, answers: list[object]) -> tuple[object, list]:
    monkeypatch.setattr("google.genai.Client", lambda **kwargs: object())
    sleeps: list[float] = []
    ex = GeminiSpecExtractor(api_key="k", sleep=sleeps.append)
    calls: list[str] = []

    def fake_generate(model: str, contents: object) -> str:
        calls.append(model)
        answer = answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return str(answer)

    monkeypatch.setattr(ex, "_generate", fake_generate)
    return ex, [calls, sleeps]


SPECS = '{"model_name": "GA 30", "summary": "ok"}'


def test_overload_is_retried_then_succeeds(monkeypatch: pytest.MonkeyPatch) -> None:
    ex, (calls, sleeps) = _extractor(monkeypatch, [FakeAPIError(503), SPECS])

    assert ex.extract(b"%PDF").model_name == "GA 30"  # type: ignore[attr-defined]
    assert calls == ["gemini-2.5-flash", "gemini-2.5-flash"]
    assert sleeps == [3.0]
    assert ex.models_used == {"gemini-2.5-flash"}  # type: ignore[attr-defined]


def test_persistent_overload_falls_back_to_the_lighter_model(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ex, (calls, _) = _extractor(monkeypatch, [FakeAPIError(503)] * 3 + [SPECS])

    ex.extract(b"%PDF")  # type: ignore[attr-defined]
    assert calls == ["gemini-2.5-flash"] * 3 + ["gemini-2.5-flash-lite"]
    assert ex.models_used == {"gemini-2.5-flash-lite"}  # type: ignore[attr-defined]


def test_overload_everywhere_gives_a_plain_message(monkeypatch: pytest.MonkeyPatch) -> None:
    from spec_extractor.extraction import ExtractionError

    ex, _ = _extractor(monkeypatch, [FakeAPIError(503)] * 4)
    with pytest.raises(ExtractionError, match="Gemini is overloaded right now"):
        ex.extract(b"%PDF")  # type: ignore[attr-defined]


def test_other_errors_are_not_retried(monkeypatch: pytest.MonkeyPatch) -> None:
    from spec_extractor.extraction import ExtractionError

    ex, (calls, _) = _extractor(monkeypatch, [FakeAPIError(400)])
    with pytest.raises(ExtractionError, match="Model request failed"):
        ex.extract(b"%PDF")  # type: ignore[attr-defined]
    assert calls == ["gemini-2.5-flash"]
