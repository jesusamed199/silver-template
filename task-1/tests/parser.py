#!/usr/bin/env python3
"""Pytest output parser for the verifier (`parse` / CLI) plus mounted contract tests.

Mounted at ``/tests/parser.py``; node IDs are normalized to ``/tests/parser.py::...``
for ``config.json`` matching (submission-1 task-assessment pattern).
"""

from __future__ import annotations

import json
import math
import os
import re
import sys
from pathlib import Path

RESULT_LINE = re.compile(r"^(PASSED|FAILED|ERROR|SKIPPED)\s+(\S+)")
_PYTEST_LINE = re.compile(
    r"^(.+::\S+)\s+(PASSED|FAILED|ERROR|SKIPPED)(?:\s+\[\s*\d+%\s*\])?\s*$"
)
_STATUS = {"PASSED": "PASSED", "FAILED": "FAILED", "ERROR": "FAILED", "SKIPPED": "SKIPPED"}

_NODEID_MOUNTED_PARSER = re.compile(r"^(.*/)?tests/parser\.py(::.+)$", re.IGNORECASE)


def _normalize_nodeid(name: str) -> str:
    key = name.replace("\\", "/")
    m = _NODEID_MOUNTED_PARSER.match(key)
    if m:
        return "/tests/parser.py" + m.group(2)
    # pytest reports ``parser.py::...`` when the test path is ``/tests/parser.py``.
    if key.startswith("parser.py::"):
        return "/tests/parser.py" + key[len("parser.py") :]
    return name


def parse(stdout: str, stderr: str) -> dict:
    tests: list[dict[str, str]] = []
    text = (stdout or "") + "\n" + (stderr or "")
    for raw in text.splitlines():
        line = raw.strip()
        # pytest -v with multiple paths under one root may print ``::node PASSED``.
        if line.startswith("::"):
            parts_ab = line.rsplit(" ", 1)
            if len(parts_ab) == 2 and parts_ab[1] in _STATUS and parts_ab[0].startswith("::"):
                tests.append(
                    {
                        "name": "/tests/parser.py" + parts_ab[0],
                        "status": _STATUS[parts_ab[1]],
                    }
                )
                continue
        m = RESULT_LINE.match(line)
        if m:
            status_raw, name = m.group(1), m.group(2)
            tests.append({"name": _normalize_nodeid(name), "status": _STATUS[status_raw]})
            continue
        m2 = _PYTEST_LINE.match(line)
        if m2:
            name, status_raw = m2.group(1), m2.group(2)
            tests.append({"name": _normalize_nodeid(name), "status": _STATUS[status_raw]})
            continue
        parts = line.rsplit(" ", 1)
        if len(parts) == 2 and parts[1] in ("PASSED", "FAILED", "ERROR", "SKIPPED"):
            name = parts[0].strip()
            if "::" in name:
                tests.append({"name": _normalize_nodeid(name), "status": _STATUS[parts[1]]})
    return {"tests": tests}


if __name__ == "__main__":
    with open(sys.argv[1]) as f:
        stdout = f.read()
    with open(sys.argv[2]) as f:
        stderr = f.read()
    with open(sys.argv[3], "w") as out:
        json.dump(parse(stdout, stderr), out, indent=2)
    raise SystemExit(0)


# --- Tests (pytest collects below this point; imports follow verifier CLI block) ---

import pytest
from hypothesis import HealthCheck, assume, given, settings
from hypothesis import strategies as st

from pyawips.analysis import turb_index as ti
from pyawips.analysis.turb_index import exposure_total_bankers_rounded
from pyawips.edex.plugin.nonconvsigmet.decoder import decode
from pyawips.edex.plugin.nonconvsigmet.parser import parse as nc_parse_sigmet
from pyawips.edex.plugin.nonconvsigmet.separator import NonConvSigmetSeparator


def shadow_patch_area_km2(vertices_deg: list[tuple[float, float]]) -> float:
    r_m = 6_371_008.8
    if len(vertices_deg) < 4:
        return 0.0
    lat = [math.radians(p[0]) for p in vertices_deg]
    lon = [math.radians(p[1]) for p in vertices_deg]
    n = len(vertices_deg) - 1
    total = 0.0
    for i in range(n):
        j = (i + 1) % n
        total += (lon[j] - lon[i]) * (2 + math.sin(lat[i]) + math.sin(lat[j]))
    area_m2 = abs(total) * (r_m**2) / 2.0
    return area_m2 / 1_000_000.0


def encoded_notice_bytes(
    *,
    seq: int,
    vertices_dm: list[tuple[tuple[str, int, int], tuple[str, int, int]]],
    layer: str,
    severity_clause: str,
) -> bytes:
    header = f"{seq:03d}\nWSUS01 KKCI 151500\nSIGE\nSIGMET X {seq} VALID 151500/151900 KKCI-\n"
    coord_tokens: list[str] = []
    for (ns, ld, lm), (ew, od, om) in vertices_dm:
        coord_tokens.append(f"{ns}{ld:02d}{lm:02d} {ew}{od:03d}{om:02d}")
    coord_block = " - ".join(coord_tokens)
    body = f"ZZZ FIR {severity_clause} TURB FCST WI {coord_block}. {layer}. STNR.\n"
    return (header + body).encode("utf-8")


def corpus_path() -> Path:
    env = os.environ.get("TASK_BUNDLE_CORPUS_PATH")
    if env:
        return Path(env)
    candidates: list[Path] = [Path("/work/data/nonconvsigmet_corpus.txt")]
    here = Path(__file__).resolve()
    if len(here.parents) > 3:
        candidates.append(
            here.parents[3]
            / "environment"
            / "pyawips"
            / "tests"
            / "fixtures"
            / "nonconvsigmet_corpus.txt"
        )
    for p in candidates:
        if p.is_file():
            return p
    pytest.fail("Bundled corpus fixture not found")


@pytest.fixture(scope="session")
def packaged_corpus_bytes() -> bytes:
    return corpus_path().read_bytes()


def _sample_fixture_path() -> Path:
    candidates = [
        Path("/app/fixtures/nonconvsigmet_sample.txt"),
        Path("/work/pyawips/tests/fixtures/nonconvsigmet_sample.txt"),
    ]
    here = Path(__file__).resolve()
    if len(here.parents) > 3:
        candidates.append(
            here.parents[3]
            / "environment"
            / "pyawips"
            / "tests"
            / "fixtures"
            / "nonconvsigmet_sample.txt"
        )
    for p in candidates:
        if p.is_file():
            return p
    pytest.fail("nonconvsigmet_sample.txt not found")


_LAYER = st.sampled_from(["SFC/FL250", "FZLVL/FL180", "FL340/FL410"])
_TAG = st.sampled_from(["SEV", "ISOL SEV", "EMBD SEV"])

_RECT_ACC = [
    (("N", 41, 20), ("W", 96, 40)),
    (("N", 41, 20), ("W", 95, 50)),
    (("N", 40, 10), ("W", 95, 50)),
    (("N", 40, 10), ("W", 96, 40)),
    (("N", 41, 20), ("W", 96, 40)),
]

_SUBTYPE = st.sampled_from(["ICE", "MTW", "IFR", "TS", "VA", "TC"])
_LAYER_GATE = st.sampled_from(["SFC/FL250", "FL180/FL340"])

_RECT_GATE = [
    (("N", 40, 15), ("W", 98, 30)),
    (("N", 40, 15), ("W", 97, 45)),
    (("N", 39, 0), ("W", 97, 45)),
    (("N", 39, 0), ("W", 98, 30)),
    (("N", 40, 15), ("W", 98, 30)),
]

_BAND = st.sampled_from(["SFC", "FZLVL", "FL180", "FL250", "FL340", "FL410", "FL450"])


def _chunks(raw: bytes) -> list[bytes]:
    sep = NonConvSigmetSeparator()
    sep.set_data(raw)
    return list(sep)


def _band_text(a: str, b: str) -> str:
    quad = (
        "ZZ FIR SEV TURB FCST WI N3000 W09000 - N3000 W08900 - "
        "N2900 W08900 - N2900 W09000 - N3000 W09000."
    )
    return f"{quad} {a}/{b}. STNR."


def _single_vertex_body(lat_d: int, lat_m: int, lon_d: int, lon_m: int) -> str:
    coord = f"N{lat_d:02d}{lat_m:02d} W{lon_d:03d}{lon_m:02d}"
    return (
        f"ZZZ FIR SEV TURB FCST WI {coord} - N{lat_d:02d}00 W{lon_d:03d}{lon_m:02d} - "
        f"N{lat_d:02d}00 W{lon_d:03d}00 - {coord}. SFC/SFC. STNR."
    )


@given(_TAG, _LAYER)
def test_stream_matches_term_product(severity_clause: str, layer: str):
    raw = encoded_notice_bytes(
        seq=7,
        vertices_dm=_RECT_ACC,
        layer=layer,
        severity_clause=severity_clause,
    )
    sep = NonConvSigmetSeparator()
    sep.set_data(raw)
    chunks = list(sep)
    assert len(chunks) == 1
    text = chunks[0].decode("utf-8", errors="replace").replace("\r", "")
    ok, w = ti.qualifies(text)
    assert ok
    verts = ti.extract_vertices(text)
    area = ti.spherical_polygon_area_km2(verts)
    d_fl = ti.fl_depth(text)
    expected = area * w * d_fl
    assert ti.aggregate_exposure(raw) == pytest.approx(expected, rel=1e-6, abs=0.05)


@given(
    st.integers(min_value=25, max_value=65),
    st.integers(min_value=1, max_value=59),
    st.integers(min_value=70, max_value=120),
    st.integers(min_value=0, max_value=59),
)
def test_extracted_scalar_matches_piecewise_linear_grid(lat_d, lat_m, lon_d, lon_m):
    alt_slope = lat_d + lat_m / 100.0
    expected = lat_d + lat_m / 60.0
    assume(abs(expected - alt_slope) > 1e-3)
    text = _single_vertex_body(lat_d, lat_m, lon_d, lon_m)
    lat, _lon = ti.extract_vertices(text)[0]
    assert lat == pytest.approx(expected, abs=1e-6)


@given(_SUBTYPE, _LAYER_GATE)
def test_noise_after_anchor_blocks(non_turb_subtype: str, layer: str):
    raw = encoded_notice_bytes(
        seq=9,
        vertices_dm=_RECT_GATE,
        layer=layer,
        severity_clause="EMBD SEV",
    )
    text = raw.decode()
    injected = text.replace(
        "ZZZ FIR EMBD SEV TURB FCST WI",
        f"ZZZ FIR EMBD SEV {non_turb_subtype} FCST WI",
    )
    injected = "CONTGS CONDTNS INCL TURB PROSE LINE.\n" + injected
    assert injected.count("TURB") >= 1
    ok, _w = ti.qualifies(injected)
    assert not ok


@given(_LAYER_GATE)
def test_modifier_rank_ordering(layer: str):
    raw_iso = encoded_notice_bytes(
        seq=3,
        vertices_dm=_RECT_GATE,
        layer=layer,
        severity_clause="ISOL SEV",
    )
    raw_embd = encoded_notice_bytes(
        seq=4,
        vertices_dm=_RECT_GATE,
        layer=layer,
        severity_clause="EMBD SEV ISOL SEV",
    )
    _ok_i, w_i = ti.qualifies(raw_iso.decode())
    _ok_e, w_e = ti.qualifies(raw_embd.decode())
    assert w_i < w_e
    assert w_i >= 2


@given(
    st.integers(min_value=28, max_value=48),
    st.integers(min_value=1, max_value=12),
    st.integers(min_value=85, max_value=115),
    st.integers(min_value=1, max_value=15),
)
def test_ring_measure_matches_shadow_impl(lat0, dlat, lon0, dlon):
    lat1 = lat0 + dlat
    lon1 = lon0 + dlon
    ring = [
        (lat0, -lon0),
        (lat0, -lon1),
        (lat1, -lon1),
        (lat1, -lon0),
        (lat0, -lon0),
    ]
    got = ti.spherical_polygon_area_km2(ring)
    exp = shadow_patch_area_km2(ring)
    assert got == pytest.approx(exp, rel=1e-4, abs=0.5)


@settings(
    max_examples=20,
    suppress_health_check=[HealthCheck.function_scoped_fixture],
    deadline=None,
)
@given(split=st.integers(min_value=0, max_value=10_000))
def test_binary_merge_invariant(packaged_corpus_bytes: bytes, split: int):
    raw = packaged_corpus_bytes
    chunks = _chunks(raw)
    n = len(chunks)
    assume(n >= 2)
    k = 1 + (split % (n - 1))
    left = b"".join(chunks[:k])
    right = b"".join(chunks[k:])
    whole = ti.aggregate_exposure(raw)
    parts = ti.aggregate_exposure(left) + ti.aggregate_exposure(right)
    assert whole == pytest.approx(parts, rel=1e-9, abs=1e-3)


@given(_BAND, _BAND)
def test_pair_swap_invariant(low: str, high: str):
    forward = ti.fl_depth(_band_text(low, high))
    backward = ti.fl_depth(_band_text(high, low))
    assert forward == backward


def test_fixture_roundtrip_emits_metadata():
    raw = _sample_fixture_path().read_bytes()
    records = decode(raw)
    assert len(records) >= 1
    assert all(r.hazard_subtype is not None for r in records)


def test_separator_finds_three_bulletins():
    raw = _sample_fixture_path().read_bytes()
    sep = NonConvSigmetSeparator()
    sep.set_data(raw)
    chunks = list(sep)
    assert len(chunks) == 3


def test_parser_extracts_subtype():
    raw = _sample_fixture_path().read_bytes()
    sep = NonConvSigmetSeparator()
    sep.set_data(raw)
    record = nc_parse_sigmet(list(sep)[1])
    assert record is not None
    assert record.hazard_subtype == "ICE"


def test_decoder_returns_records():
    raw = _sample_fixture_path().read_bytes()
    records = decode(raw)
    assert len(records) == 3
    subtypes = {r.hazard_subtype for r in records}
    assert {"TURB", "ICE", "MTW"}.issubset(subtypes)


def test_answer_file_matches_bankers_total():
    """Integration check: agent-written ``answer.txt`` matches reference implementation."""
    import re

    corp = Path("/work/data/nonconvsigmet_corpus.txt")
    if not corp.is_file():
        corp = corpus_path()
    p = Path("/work/output/answer.txt")
    assert p.is_file(), "missing /work/output/answer.txt"
    raw = p.read_bytes()
    assert not raw.endswith(b"\n") and not raw.endswith(b"\r"), "answer must have no trailing newline"
    s = raw.decode("ascii")
    assert not any(c.isspace() for c in s), "answer must have no whitespace"
    assert re.fullmatch(r"-?(0|[1-9][0-9]*)", s), "answer must be plain signed integer text"
    assert int(s) == pytest.approx(exposure_total_bankers_rounded(corp.read_bytes()), abs=1)
