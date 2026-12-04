"""Model-backed datasheet extraction."""

from __future__ import annotations

import time
from collections.abc import Callable
from typing import TYPE_CHECKING, Protocol

from pydantic import ValidationError

from spec_extractor.schemas import CompressorSpecs

if TYPE_CHECKING:
    from google.genai import types

EXTRACTION_PROMPT = (
    "Extract the technical specifications from this equipment datasheet. "
    "If the datasheet covers a range of models, use the highest rated values. "
    "Leave any specification that is not stated as null; do not estimate."
)

MAX_PDF_BYTES = 20 * 1024 * 1024  # Gemini's limit for inline request data


# JSON-schema responses (response_mime_type + response_schema) are only available on the
# v1beta endpoint. Set it explicitly so a change in the SDK's default cannot break extraction.
GEMINI_API_VERSION = "v1beta"

# Gemini answers 429/5xx when it is overloaded ("503 UNAVAILABLE: high demand"). Those are
# retried after a pause, then sent once more to a lighter fallback model. Other errors are not.
TRANSIENT_CODES = {429, 500, 502, 503, 504}
RETRY_DELAYS_SECONDS = (3.0, 8.0)
DEFAULT_FALLBACK_MODEL = "gemini-2.5-flash-lite"


class ExtractionError(RuntimeError):
    pass


class SpecExtractor(Protocol):
    def extract(self, pdf_bytes: bytes) -> CompressorSpecs: ...


class GeminiSpecExtractor:
    """Sends the PDF inline, so no copy is stored in Gemini's file service."""

    def __init__(
        self,
        api_key: str,
        model: str = "gemini-2.5-flash",
        fallback_model: str | None = DEFAULT_FALLBACK_MODEL,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        from google import genai
        from google.genai import types

        self._client = genai.Client(
            api_key=api_key,
            http_options=types.HttpOptions(api_version=GEMINI_API_VERSION),
        )
        self._model = model
        self._fallback = fallback_model if fallback_model and fallback_model != model else None
        self._sleep = sleep
        # Which model produced each successful extraction, so the UI can say so.
        self.models_used: set[str] = set()

    def _generate(self, model: str, contents: list[types.PartUnionDict]) -> str | None:
        from google.genai import types

        response = self._client.models.generate_content(
            model=model,
            contents=contents,
            config=types.GenerateContentConfig(
                response_mime_type="application/json",
                response_schema=CompressorSpecs,
                temperature=0.0,
            ),
        )
        text: str | None = response.text
        return text

    def extract(self, pdf_bytes: bytes) -> CompressorSpecs:
        from google.genai import types

        if len(pdf_bytes) > MAX_PDF_BYTES:
            raise ExtractionError("PDF is larger than the 20 MB request limit.")
        contents: list[types.PartUnionDict] = [
            types.Part.from_bytes(data=pdf_bytes, mime_type="application/pdf"),
            types.Part.from_text(text=EXTRACTION_PROMPT),
        ]
        attempts = [(self._model, d) for d in (*RETRY_DELAYS_SECONDS, None)]
        if self._fallback:
            attempts.append((self._fallback, None))
        text: str | None = None
        for i, (model, delay) in enumerate(attempts):
            try:
                text = self._generate(model, contents)
                self.models_used.add(model)
                break
            except Exception as exc:
                if getattr(exc, "code", None) not in TRANSIENT_CODES:
                    raise ExtractionError(f"Model request failed: {exc}") from exc
                if i == len(attempts) - 1:
                    raise ExtractionError(
                        f"Gemini is overloaded right now ({getattr(exc, 'code', '')} "
                        f"{getattr(exc, 'status', '') or ''}) and did not answer after "
                        f"{len(attempts)} tries. Wait a minute and run the extraction again."
                    ) from exc
                if delay:
                    self._sleep(delay)

        if not text:
            raise ExtractionError("Model returned an empty response.")
        try:
            return CompressorSpecs.model_validate_json(text)
        except ValidationError as exc:
            raise ExtractionError("Model output did not match the specification schema.") from exc
