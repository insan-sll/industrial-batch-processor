from __future__ import annotations

from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from spec_extractor.pipeline import load_samples
from spec_extractor.schemas import CompressorSpecs

ROOT = Path(__file__).resolve().parent.parent
APP = str(ROOT / "industrial_app.py")


def test_sample_loader_reads_the_three_bundled_pdfs() -> None:
    samples = load_samples(ROOT / "samples")

    assert [name for name, _ in samples] == [
        "datasheet_atlas_copco_ga15-30.pdf",
        "datasheet_elgi_reciprocating.pdf",
        "datasheet_rotrex_ek40.pdf",
    ]
    assert all(data.startswith(b"%PDF") and len(data) > 1000 for _, data in samples)


def test_sample_loader_ignores_other_files(tmp_path: Path) -> None:
    (tmp_path / "b.pdf").write_bytes(b"%PDF-b")
    (tmp_path / "a.pdf").write_bytes(b"%PDF-a")
    (tmp_path / "notes.txt").write_text("x")

    assert load_samples(tmp_path) == [("a.pdf", b"%PDF-a"), ("b.pdf", b"%PDF-b")]


class FakeExtractor:
    def __init__(self, api_key: str, model: str, fallback_model: str | None = None) -> None:
        self.models_used: set[str] = set()

    def extract(self, pdf_bytes: bytes) -> CompressorSpecs:
        assert pdf_bytes.startswith(b"%PDF")
        self.models_used.add("fake-model")
        return CompressorSpecs(
            model_name=f"model-{len(pdf_bytes)}", max_supported_power_kw=30.0, summary="test"
        )


def test_sample_button_runs_the_batch_in_one_click(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    monkeypatch.setenv("REQUEST_INTERVAL_SECONDS", "0")
    monkeypatch.setattr("spec_extractor.extraction.GeminiSpecExtractor", FakeExtractor)

    at = AppTest.from_file(APP, default_timeout=30).run()
    assert at.info  # asks for samples or uploads first

    at.button(key="load_samples").click().run()
    selected = next(m.value for m in at.markdown if "Sample datasheets" in m.value)
    assert "datasheet_rotrex_ek40.pdf" in selected

    at.button(key="extract").click().run()
    assert not at.exception
    assert len(at.dataframe[0].value) == 3
    assert any("Extracted with fake-model." in c.value for c in at.caption)

    at.button(key="clear").click().run()
    assert not at.exception
    assert at.info and not at.dataframe
