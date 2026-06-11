"""Unit tests for the System Blueprint organ (v2). Pure, stdlib-only."""
import json
from pathlib import Path

import pytest

from organ import (
    decide,
    _coerce_int_list,
    _normalise_blueprint,
    _mermaid_for_blueprint,
    _module_confidence,
    _extract_data_sources,
    _detect_integrations,
    THEMES,
)


# --------------------------------------------------------------------------- #
# Contract shape
# --------------------------------------------------------------------------- #
def _assert_contract(result):
    assert isinstance(result, dict)
    assert "output" in result and isinstance(result["output"], dict)
    assert "rationale" in result and isinstance(result["rationale"], str)
    assert "self_metric" in result and isinstance(result["self_metric"], dict)
    conf = result["self_metric"]["confidence"]
    assert isinstance(conf, (int, float))
    assert 0.0 <= conf <= 1.0
    out = result["output"]
    for key in (
        "elevator_pitch", "problem_statement", "primary_users", "modules",
        "integrations", "risks_and_gaps", "mermaid",
    ):
        assert key in out, f"missing output key {key!r}"
    assert isinstance(out["modules"], list)
    assert isinstance(out["mermaid"], str)
    assert out["mermaid"].startswith("flowchart LR")


def test_empty_state_failsafe():
    result = decide({}, {})
    _assert_contract(result)
    assert result["output"]["modules"] == []
    assert result["self_metric"]["fact_count"] == 0
    assert result["self_metric"]["confidence"] <= 0.3


def test_none_state_failsafe():
    _assert_contract(decide(None, None))


def test_malformed_facts_dropped():
    state = {"facts": ["not a dict", {"no_fact_key": 1}, {"fact": "  "}, 42]}
    result = decide(state, {})
    _assert_contract(result)
    assert result["output"]["modules"] == []


def test_basic_synthesis():
    state = {
        "tenant_name": "AV Dawson",
        "facts": [
            {"interview_id": 1, "fact": "We track certs in cert-tracker.xlsx",
             "theme": "data_location", "confidence": "high",
             "source_role": "Operations Manager"},
            {"interview_id": 2, "fact": "Chasing expiring tickets wastes 3 weeks a year",
             "theme": "pain_point", "confidence": "high",
             "source_role": "Operations Manager", "numbers": "3 weeks"},
            {"interview_id": 3, "fact": "Payroll exports to SAP every Friday",
             "theme": "process", "confidence": "medium", "source_role": "Finance"},
        ],
    }
    result = decide(state, {})
    _assert_contract(result)
    out = result["output"]
    assert len(out["modules"]) == 3  # one per distinct theme
    assert any("AV Dawson" in out["elevator_pitch"] for _ in [0])
    # SAP detected as an integration
    names = {i["name"] for i in out["integrations"]}
    assert "SAP" in names
    # data source extracted
    all_sources = [s for m in out["modules"] for s in m["data_sources"]]
    assert "cert-tracker.xlsx" in all_sources
    # primary users grouped by role
    roles = {u["role"] for u in out["primary_users"]}
    assert {"Operations Manager", "Finance"} <= roles


def test_supporting_facts_are_ints():
    state = {"facts": [
        {"interview_id": "iv#7", "fact": "Manual data entry is error-prone",
         "theme": "pain_point", "confidence": "high"},
    ]}
    out = decide(state, {})["output"]
    for m in out["modules"]:
        assert all(isinstance(x, int) for x in m["supporting_facts"])
    assert out["modules"][0]["supporting_facts"] == [7]


def test_risks_from_pain_and_safety():
    state = {"facts": [
        {"interview_id": 1, "fact": "Forklifts operate near pedestrians unsupervised",
         "theme": "risk_safety", "confidence": "high"},
        {"interview_id": 2, "fact": "Double data entry across two systems",
         "theme": "pain_point", "confidence": "medium"},
    ]}
    out = decide(state, {})["output"]
    assert len(out["risks_and_gaps"]) == 2
    assert all({"risk", "why", "mitigation"} <= set(r) for r in out["risks_and_gaps"])


def test_min_facts_per_module_filter():
    state = {"facts": [
        {"interview_id": 1, "fact": "A", "theme": "process", "confidence": "low"},
        {"interview_id": 2, "fact": "B", "theme": "process", "confidence": "low"},
        {"interview_id": 3, "fact": "C", "theme": "pain_point", "confidence": "low"},
    ]}
    # require >=2 facts per module → only 'process' qualifies
    out = decide(state, {"min_facts_per_module": 2})["output"]
    assert len(out["modules"]) == 1
    assert out["modules"][0]["themes"] == ["process"]


def test_determinism():
    state = {"facts": [
        {"interview_id": 1, "fact": "Track maintenance in a spreadsheet",
         "theme": "data_location", "confidence": "high", "source_role": "Engineer"},
        {"interview_id": 2, "fact": "Reporting to the board takes days",
         "theme": "time_spent", "confidence": "medium", "source_role": "Director"},
    ]}
    r1 = decide(state, {})
    r2 = decide(state, {})
    assert json.dumps(r1, sort_keys=True) == json.dumps(r2, sort_keys=True)


def test_confidence_scales_with_evidence():
    sparse = decide({"facts": [
        {"interview_id": 1, "fact": "One weak signal", "theme": "process", "confidence": "low"},
    ]}, {})
    rich_facts = [
        {"interview_id": i, "fact": f"Strong signal {i} about operations",
         "theme": THEMES[i % len(THEMES)], "confidence": "high", "source_role": "Ops"}
        for i in range(1, 16)
    ]
    rich = decide({"facts": rich_facts}, {})
    assert rich["self_metric"]["confidence"] > sparse["self_metric"]["confidence"]


def test_unknown_theme_coerced_to_process():
    out = decide({"facts": [
        {"interview_id": 1, "fact": "Something", "theme": "made_up", "confidence": "high"},
    ]}, {})["output"]
    assert out["modules"][0]["themes"] == ["process"]


# --------------------------------------------------------------------------- #
# Ported-helper unit tests
# --------------------------------------------------------------------------- #
def test_coerce_int_list():
    assert _coerce_int_list(["iv#3", "iv#5"]) == [3, 5]
    assert _coerce_int_list("iv#3, iv#7") == [3, 7]
    assert _coerce_int_list([3, 3, 5]) == [3, 5]
    assert _coerce_int_list(None) == []
    assert _coerce_int_list([True, 4, 4.0]) == [4]


def test_normalise_blueprint_defaults():
    n = _normalise_blueprint({})
    for key in ("primary_users", "modules", "integrations", "risks_and_gaps"):
        assert n[key] == []
    assert n["elevator_pitch"] == ""


def test_normalise_blueprint_coerces_and_defaults_module():
    n = _normalise_blueprint({"modules": [{"name": "M", "supporting_facts": ["iv#2"]}]})
    m = n["modules"][0]
    assert m["supporting_facts"] == [2]
    assert m["confidence"] == "medium"
    assert m["capabilities"] == [] and m["data_sources"] == []


def test_mermaid_renders_nodes_and_classdefs():
    bp = _normalise_blueprint({
        "primary_users": [{"role": "Ops"}],
        "modules": [{"name": "Cert register", "themes": ["data_location"],
                     "data_sources": ["certs.xlsx"], "integrations": ["SAP"]}],
        "integrations": [{"name": "SAP"}],
    })
    mm = _mermaid_for_blueprint(bp)
    assert mm.startswith("flowchart LR")
    assert "Cert register" in mm
    assert "classDef theme_data_location" in mm
    assert "certs.xlsx" in mm
    assert "SAP" in mm


def test_mermaid_escapes_quotes():
    bp = _normalise_blueprint({"modules": [{"name": 'A "quoted" module', "themes": ["process"]}]})
    mm = _mermaid_for_blueprint(bp)
    assert r"\"quoted\"" in mm


def test_module_confidence():
    high = [{"confidence": "high"}, {"confidence": "high"}]
    assert _module_confidence(high) == "high"
    single_low = [{"confidence": "low"}]
    assert _module_confidence(single_low) == "low"


def test_extract_data_sources():
    facts = [{"fact": "Stored in 'shift-rota.xlsx' and the master.csv file"}]
    srcs = _extract_data_sources(facts)
    assert "shift-rota.xlsx" in srcs
    assert "master.csv" in srcs


def test_detect_integrations_word_boundary():
    assert _detect_integrations("exports to SAP nightly") == ["SAP"]
    assert _detect_integrations("no systems here") == []


def test_samples_conform():
    samples_dir = Path(__file__).parent / "samples"
    for sample in sorted(samples_dir.glob("*.json")):
        payload = json.loads(sample.read_text())
        result = decide(payload.get("state", {}), payload.get("context", {}))
        _assert_contract(result)
