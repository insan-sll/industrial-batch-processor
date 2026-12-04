"""Streamlit front end for the datasheet batch processor."""

from __future__ import annotations

import os
from pathlib import Path

import streamlit as st

from spec_extractor.extraction import DEFAULT_FALLBACK_MODEL, GeminiSpecExtractor
from spec_extractor.pipeline import (
    DatasheetResult,
    comparison_frame,
    load_samples,
    process_datasheets,
    to_csv_bytes,
)

SAMPLES_DIR = Path(__file__).resolve().parent / "samples"

st.set_page_config(page_title="Insan | Datasheet Batch", layout="wide")
st.title("Industrial Datasheet Batch Processor")
st.write(
    "Load the three sample datasheets or upload your own compressor datasheets as PDF to build "
    "one comparison table with standardized units. Missing values stay empty instead of being "
    "estimated."
)

api_key = os.environ.get("GEMINI_API_KEY")
if not api_key:
    st.error("GEMINI_API_KEY is not set. Add it to the environment or to Streamlit secrets.")
    st.stop()

model = os.environ.get("GEMINI_MODEL", "gemini-2.5-flash")
# Used only when the main model is overloaded; set to an empty string to disable.
fallback = os.environ.get("GEMINI_FALLBACK_MODEL", DEFAULT_FALLBACK_MODEL) or None
interval = float(os.environ.get("REQUEST_INTERVAL_SECONDS", "4"))


@st.cache_resource
def get_extractor(key: str, model_name: str, fallback_name: str | None) -> GeminiSpecExtractor:
    return GeminiSpecExtractor(api_key=key, model=model_name, fallback_model=fallback_name)


# The batch is either the bundled samples or the visitor's uploads, kept in session state so
# switching between them works. Clearing bumps the uploader key, which empties the uploader.
st.session_state.setdefault("uploader_round", 0)
sample_col, upload_col = st.columns(2)
with sample_col:
    if st.button(
        "Load 3 Sample OEM Datasheets (Atlas Copco, ELGi, Rotrex)",
        type="primary",
        key="load_samples",
    ):
        st.session_state["batch"] = ("samples", load_samples(SAMPLES_DIR))
        st.session_state["uploader_round"] += 1  # empty the uploader so the samples stay selected
        st.rerun()
    st.caption(
        "Publicly published manufacturer datasheets: an Atlas Copco GA rotary screw series, "
        "an ELGi reciprocating range and a Rotrex fuel-cell compressor."
    )
with upload_col:
    uploaded = st.file_uploader(
        "…or upload your own datasheets (PDF)",
        type=["pdf"],
        accept_multiple_files=True,
        key=f"uploader_{st.session_state['uploader_round']}",
    )
if uploaded:
    files_in = [(f.name, f.getvalue()) for f in uploaded]
    if st.session_state.get("batch") != ("uploads", files_in):
        st.session_state["batch"] = ("uploads", files_in)

batch: tuple[str, list[tuple[str, bytes]]] | None = st.session_state.get("batch")
if not batch or not batch[1]:
    st.info("Load the three sample datasheets, or upload your own PDFs.")
    st.stop()

source, files = batch
label = "Sample datasheets" if source == "samples" else "Your uploads"
st.markdown(f"**{label}:** " + ", ".join(name for name, _ in files))
run_col, clear_col = st.columns([1, 1])
run = run_col.button("Extract specifications", type="primary", key="extract")
if clear_col.button("Clear selection", key="clear"):
    st.session_state.pop("batch", None)
    st.session_state["uploader_round"] += 1
    st.rerun()

if run:
    st.session_state.pop("table", None)
    extractor = get_extractor(api_key, model, fallback)
    extractor.models_used.clear()
    results: list[DatasheetResult] = []
    progress = st.progress(0.0, text="Starting...")

    for done, result in enumerate(process_datasheets(files, extractor, interval), start=1):
        results.append(result)
        if result.error:
            st.warning(f"{result.source_file}: extraction failed ({result.error})")
        progress.progress(done / len(files), text=f"Processed {done} of {len(files)}")
    progress.empty()

    table = comparison_frame(results)
    if table.empty:
        st.error("No datasheets were extracted successfully.")
        st.stop()
    # Kept with its batch, so the table survives reruns such as the CSV download.
    st.session_state["table"] = (batch, table, sorted(extractor.models_used))

shown = st.session_state.get("table")
if shown is not None and shown[0] == batch:
    table, models = shown[1], shown[2]
    st.subheader("Specification comparison")
    st.caption(
        "Completeness is the share of comparison fields the datasheet states. "
        "Warnings flag values that look implausible and should be checked against the PDF. "
        "The summary column is model-generated."
        + (f" Extracted with {', '.join(models)}." if models else "")
    )
    st.dataframe(
        table,
        hide_index=True,
        column_config={
            "completeness": st.column_config.ProgressColumn(
                "completeness", min_value=0.0, max_value=1.0, format="percent"
            )
        },
    )
    st.download_button(
        "Download comparison CSV",
        data=to_csv_bytes(table),
        file_name="datasheet_comparison.csv",
        mime="text/csv",
        type="primary",
    )
