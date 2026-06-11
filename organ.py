#!/usr/bin/env python3
"""System Blueprint Organ (v2) — pure decision logic per orchestrator CONTRACT.

Extracted from discovery-engine ``app/services/system_blueprint.py``. The
service there asks Claude to synthesise a "system blueprint" from interview
facts, then *deterministically* normalises the payload and renders a Mermaid
architecture diagram server-side.

This organ is the **pure core** of that flow: it synthesises a blueprint from
extracted interview facts using only deterministic, stdlib-only logic —
grouping facts by discovery theme into modules, by source role into primary
users, fishing concrete data-sources / integrations / risks out of the facts,
scoring confidence from supporting-fact counts, and rendering the Mermaid
diagram. The Claude call is the *impure* part of the source and is deliberately
NOT carried over — an organ must be deterministic, side-effect-free, and
stdlib-only (no DB, no network, no env reads).

The ``_normalise_blueprint`` and ``_mermaid_for_blueprint`` helpers are ported
faithfully from the source so the diagram and shape contracts match.

Signature: decide(state: dict, context: dict) -> dict
Returns:   {output, rationale, self_metric} with self_metric.confidence in [0, 1].

Contract
--------
INPUT state:
  {
    "facts": [
      {"interview_id": 1, "fact": "...", "theme": "pain_point",
       "confidence": "high", "source_role": "Operations Manager",
       "numbers": "3 weeks"}
    ],
    "tenant_name": "Example Org",
    "tenant_description": "Internal operations platform"
  }
INPUT context (all optional):
  {
    "min_facts_per_module": 1,        # drop themes with fewer supporting facts
    "theme_labels": {"pain_point": "Pain points & friction"}
  }
OUTPUT output:
  {
    "elevator_pitch", "problem_statement", "primary_users", "modules",
    "integrations", "risks_and_gaps", "mermaid"
  }
"""
import json
import re
from typing import Any, Dict, List, Optional, Tuple

# The seven discovery themes (from system_blueprint.py / the discovery packs).
THEMES = (
    "process",
    "data_location",
    "pain_point",
    "time_spent",
    "business_impact",
    "risk_safety",
    "labour_cost",
)

_CONFIDENCE_RANK = {"high": 3, "medium": 2, "low": 1}

# Human-readable module names per theme. Overridable via context["theme_labels"].
_DEFAULT_THEME_LABELS = {
    "process": "Process & workflow",
    "data_location": "Data register",
    "pain_point": "Friction tracker",
    "time_spent": "Time & effort tracker",
    "business_impact": "Business-impact dashboard",
    "risk_safety": "Risk & safety register",
    "labour_cost": "Labour & cost register",
}

# Cheap keyword detectors for integrations named inside fact text. Deterministic
# and conservative — only systems explicitly mentioned surface (the source's
# "never invent systems" rule).
_KNOWN_INTEGRATIONS = (
    "SAP", "Navis", "Gmail", "Outlook", "Excel", "Salesforce", "Xero",
    "QuickBooks", "Sage", "SharePoint", "Slack", "Teams", "Google Calendar",
    "Google Drive", "Dropbox", "Power BI", "Tableau",
)


# --------------------------------------------------------------------------- #
# Public entry point
# --------------------------------------------------------------------------- #
def decide(state: Dict[str, Any], context: Dict[str, Any]) -> Dict[str, Any]:
    """Synthesise a system blueprint from interview facts. Pure & deterministic.

    Fail-safe: empty / malformed state returns a valid skeleton blueprint with
    low confidence rather than raising.
    """
    context = context or {}
    facts = _clean_facts((state or {}).get("facts"))
    tenant_name = str((state or {}).get("tenant_name") or "the organisation").strip()
    tenant_description = str((state or {}).get("tenant_description") or "").strip()

    if not facts:
        skeleton = _normalise_blueprint({})
        skeleton["mermaid"] = _mermaid_for_blueprint(skeleton)
        return {
            "output": skeleton,
            "rationale": "No facts provided; returning empty blueprint skeleton.",
            "self_metric": {"confidence": 0.2, "fact_count": 0, "module_count": 0},
        }

    theme_labels = {**_DEFAULT_THEME_LABELS, **(context.get("theme_labels") or {})}
    min_facts = _coerce_positive_int(context.get("min_facts_per_module"), default=1)

    by_theme = _group_by_theme(facts)
    by_role = _group_by_role(facts)

    modules = _build_modules(by_theme, theme_labels, min_facts)
    primary_users = _build_primary_users(by_role)
    integrations = _build_integrations(facts)
    risks = _build_risks(by_theme)

    blueprint = {
        "elevator_pitch": _elevator_pitch(tenant_name, modules),
        "problem_statement": _problem_statement(tenant_name, by_theme),
        "primary_users": primary_users,
        "modules": modules,
        "integrations": integrations,
        "risks_and_gaps": risks,
    }
    blueprint = _normalise_blueprint(blueprint)
    blueprint["mermaid"] = _mermaid_for_blueprint(blueprint)

    confidence = _compute_confidence(facts, modules, by_theme)
    rationale = (
        f"Blueprint synthesised from {len(facts)} fact(s) across "
        f"{len(by_theme)} theme(s) → {len(modules)} module(s), "
        f"{len(primary_users)} user role(s), {len(integrations)} integration(s)."
    )
    return {
        "output": blueprint,
        "rationale": rationale,
        "self_metric": {
            "confidence": confidence,
            "fact_count": len(facts),
            "module_count": len(modules),
        },
    }


# --------------------------------------------------------------------------- #
# Fact ingestion
# --------------------------------------------------------------------------- #
def _clean_facts(raw: Any) -> List[Dict[str, Any]]:
    """Keep only well-formed fact dicts; normalise theme + confidence."""
    if not isinstance(raw, list):
        return []
    out: List[Dict[str, Any]] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        text = str(item.get("fact") or "").strip()
        if not text:
            continue
        theme = str(item.get("theme") or "process").strip().lower()
        if theme not in THEMES:
            theme = "process"
        conf = str(item.get("confidence") or "medium").strip().lower()
        if conf not in _CONFIDENCE_RANK:
            conf = "medium"
        out.append({
            "interview_id": _first_int(item.get("interview_id")),
            "fact": text,
            "theme": theme,
            "confidence": conf,
            "source_role": str(item.get("source_role") or "").strip(),
            "numbers": str(item.get("numbers") or "").strip(),
        })
    return out


def _group_by_theme(facts: List[Dict[str, Any]]) -> Dict[str, List[Dict[str, Any]]]:
    grouped: Dict[str, List[Dict[str, Any]]] = {}
    for f in facts:
        grouped.setdefault(f["theme"], []).append(f)
    # Deterministic ordering: by canonical theme order.
    return {t: grouped[t] for t in THEMES if t in grouped}


def _group_by_role(facts: List[Dict[str, Any]]) -> Dict[str, List[Dict[str, Any]]]:
    grouped: Dict[str, List[Dict[str, Any]]] = {}
    for f in facts:
        role = f["source_role"] or "Staff"
        grouped.setdefault(role, []).append(f)
    return {r: grouped[r] for r in sorted(grouped)}


# --------------------------------------------------------------------------- #
# Synthesis (deterministic heuristics replacing the Claude call)
# --------------------------------------------------------------------------- #
def _build_modules(
    by_theme: Dict[str, List[Dict[str, Any]]],
    theme_labels: Dict[str, str],
    min_facts: int,
) -> List[Dict[str, Any]]:
    modules: List[Dict[str, Any]] = []
    for theme, theme_facts in by_theme.items():
        if len(theme_facts) < min_facts:
            continue
        supporting = [f["interview_id"] for f in theme_facts if f["interview_id"] is not None]
        data_sources = _extract_data_sources(theme_facts)
        integrations = _extract_integration_names(theme_facts)
        capabilities = _capabilities_from_facts(theme_facts)
        modules.append({
            "name": theme_labels.get(theme, theme.replace("_", " ").title()),
            "purpose": (
                f"Consolidate {theme.replace('_', ' ')} insights surfaced "
                f"across {len(theme_facts)} interview fact(s)."
            ),
            "capabilities": capabilities,
            "data_sources": data_sources,
            "integrations": integrations,
            "supporting_facts": supporting,
            "confidence": _module_confidence(theme_facts),
            "themes": [theme],
            "screen_concept": (
                f"A {theme_labels.get(theme, theme).lower()} screen listing each "
                f"item with its source, owner, and current status."
            ),
        })
    # Strongest-evidence modules first (most supporting facts, then confidence).
    modules.sort(
        key=lambda m: (len(m["supporting_facts"]), _CONFIDENCE_RANK.get(m["confidence"], 0)),
        reverse=True,
    )
    return modules


def _capabilities_from_facts(theme_facts: List[Dict[str, Any]]) -> List[str]:
    """Derive 3-6 capability bullets from the fact texts (deterministic)."""
    caps: List[str] = []
    seen = set()
    for f in theme_facts:
        cap = _summarise(f["fact"])
        key = cap.lower()
        if cap and key not in seen:
            seen.add(key)
            caps.append(cap)
        if len(caps) >= 6:
            break
    return caps or ["Capture and track items in this area."]


def _build_primary_users(by_role: Dict[str, List[Dict[str, Any]]]) -> List[Dict[str, Any]]:
    users: List[Dict[str, Any]] = []
    for role, role_facts in by_role.items():
        evidence = [f["interview_id"] for f in role_facts if f["interview_id"] is not None]
        users.append({
            "role": role,
            "what_they_need": _need_from_facts(role_facts),
            "evidence_facts": evidence,
        })
    # Roles with the most evidence first.
    users.sort(key=lambda u: len(u["evidence_facts"]), reverse=True)
    return users


def _build_integrations(facts: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    found: Dict[str, List[int]] = {}
    for f in facts:
        for name in _detect_integrations(f["fact"]):
            found.setdefault(name, [])
            if f["interview_id"] is not None and f["interview_id"] not in found[name]:
                found[name].append(f["interview_id"])
    out = [
        {
            "name": name,
            "purpose": f"Mentioned in discovery as a system to hook into.",
            "supporting_facts": ids,
        }
        for name, ids in found.items()
    ]
    out.sort(key=lambda i: (-len(i["supporting_facts"]), i["name"]))
    return out


def _build_risks(by_theme: Dict[str, List[Dict[str, Any]]]) -> List[Dict[str, Any]]:
    risks: List[Dict[str, Any]] = []
    for theme in ("pain_point", "risk_safety"):
        for f in by_theme.get(theme, []):
            risks.append({
                "risk": _summarise(f["fact"]),
                "why": (
                    "Flagged as a safety concern during discovery."
                    if theme == "risk_safety"
                    else "Raised as friction in current operations."
                ),
                "mitigation": "Address in the proposed module that owns this theme.",
            })
        if len(risks) >= 8:
            break
    return risks[:8]


# --------------------------------------------------------------------------- #
# Text helpers (pure, stdlib-only)
# --------------------------------------------------------------------------- #
def _summarise(text: str, max_words: int = 14) -> str:
    """Compress a fact to a short bullet without inventing content."""
    words = text.strip().split()
    if len(words) <= max_words:
        return text.strip().rstrip(".")
    return " ".join(words[:max_words]).rstrip(",;:") + "…"


def _need_from_facts(role_facts: List[Dict[str, Any]]) -> str:
    # Prefer the highest-confidence pain_point/time_spent fact for this role.
    ranked = sorted(
        role_facts,
        key=lambda f: (
            _CONFIDENCE_RANK.get(f["confidence"], 0),
            f["theme"] in ("pain_point", "time_spent"),
        ),
        reverse=True,
    )
    return _summarise(ranked[0]["fact"], max_words=18) if ranked else "Operational support."


def _extract_data_sources(theme_facts: List[Dict[str, Any]]) -> List[str]:
    """Pull concrete data-source names (file/system-shaped tokens) from facts."""
    sources: List[str] = []
    seen = set()
    # Filenames (foo.xlsx), capitalised system-ish phrases, quoted names.
    pat = re.compile(r"[\"']([^\"']{2,40})[\"']|(\b[\w\-]+\.(?:xlsx?|csv|docx?|pdf|db))\b")
    for f in theme_facts:
        for m in pat.finditer(f["fact"]):
            name = (m.group(1) or m.group(2) or "").strip()
            key = name.lower()
            if name and key not in seen:
                seen.add(key)
                sources.append(name)
            if len(sources) >= 6:
                return sources
    return sources


def _detect_integrations(text: str) -> List[str]:
    hits = []
    for name in _KNOWN_INTEGRATIONS:
        if re.search(r"\b" + re.escape(name) + r"\b", text, re.IGNORECASE):
            hits.append(name)
    return hits


def _extract_integration_names(theme_facts: List[Dict[str, Any]]) -> List[str]:
    names: List[str] = []
    seen = set()
    for f in theme_facts:
        for name in _detect_integrations(f["fact"]):
            if name not in seen:
                seen.add(name)
                names.append(name)
    return names


def _module_confidence(theme_facts: List[Dict[str, Any]]) -> str:
    """high if multiple high-confidence facts, low if a single weak fact."""
    high = sum(1 for f in theme_facts if f["confidence"] == "high")
    if high >= 2 or (high >= 1 and len(theme_facts) >= 3):
        return "high"
    if len(theme_facts) >= 2 or high >= 1:
        return "medium"
    return "low"


def _elevator_pitch(tenant_name: str, modules: List[Dict[str, Any]]) -> str:
    if not modules:
        return f"A lightweight operations tool for {tenant_name}."
    top = ", ".join(m["name"].lower() for m in modules[:3])
    return (
        f"A single operations platform for {tenant_name}, consolidating "
        f"{top} into one place. Built from what the team already does, so "
        f"nothing has to be reinvented."
    )


def _problem_statement(tenant_name: str, by_theme: Dict[str, List[Dict[str, Any]]]) -> str:
    pains = by_theme.get("pain_point", []) + by_theme.get("time_spent", [])
    if not pains:
        return (
            f"{tenant_name} runs critical operations across scattered tools and "
            f"spreadsheets, with no single source of truth."
        )
    lead = _summarise(pains[0]["fact"], max_words=20)
    return (
        f"{tenant_name} loses time and visibility today: {lead}. These gaps "
        f"surfaced repeatedly across discovery interviews and motivate the "
        f"modules below."
    )


def _compute_confidence(
    facts: List[Dict[str, Any]],
    modules: List[Dict[str, Any]],
    by_theme: Dict[str, List[Dict[str, Any]]],
) -> float:
    """Confidence scales with fact volume, theme coverage, and evidence strength."""
    if not facts:
        return 0.2
    coverage = len(by_theme) / len(THEMES)  # 0..1 across the seven themes
    volume = min(1.0, len(facts) / 20.0)    # saturates at ~20 facts
    high_frac = sum(1 for f in facts if f["confidence"] == "high") / len(facts)
    score = 0.35 + 0.25 * coverage + 0.25 * volume + 0.15 * high_frac
    return round(max(0.1, min(1.0, score)), 2)


def _coerce_positive_int(raw: Any, default: int) -> int:
    try:
        v = int(raw)
        return v if v >= 1 else default
    except (TypeError, ValueError):
        return default


def _first_int(raw: Any) -> Optional[int]:
    if isinstance(raw, bool):
        return None
    if isinstance(raw, int):
        return raw
    if isinstance(raw, float):
        return int(raw)
    m = re.search(r"\d+", str(raw or ""))
    return int(m.group(0)) if m else None


# --------------------------------------------------------------------------- #
# Ported verbatim-in-spirit from system_blueprint.py (deterministic helpers)
# --------------------------------------------------------------------------- #
def _coerce_int_list(raw: Any) -> List[int]:
    """Extract a deduped list of ints from messy input (ported from source)."""
    out: List[int] = []
    if raw is None:
        return out
    if isinstance(raw, str):
        raw = [p for p in re.split(r"[,\s]+", raw) if p]
    if not isinstance(raw, (list, tuple, set)):
        raw = [raw]
    for item in raw:
        if isinstance(item, bool):
            continue
        if isinstance(item, int):
            out.append(item)
            continue
        if isinstance(item, float):
            out.append(int(item))
            continue
        m = re.search(r"\d+", str(item))
        if m:
            try:
                out.append(int(m.group(0)))
            except ValueError:
                pass
    seen: set = set()
    uniq: List[int] = []
    for i in out:
        if i not in seen:
            seen.add(i)
            uniq.append(i)
    return uniq


def _normalise_blueprint(data: Any) -> Dict[str, Any]:
    """Ensure all top-level lists exist and fact IDs are ints (ported)."""
    data = dict(data) if isinstance(data, dict) else {}
    data.setdefault("elevator_pitch", "")
    data.setdefault("problem_statement", "")
    data.setdefault("primary_users", [])
    data.setdefault("modules", [])
    data.setdefault("integrations", [])
    data.setdefault("risks_and_gaps", [])

    if isinstance(data.get("primary_users"), list):
        for u in data["primary_users"]:
            if isinstance(u, dict):
                u["evidence_facts"] = _coerce_int_list(u.get("evidence_facts"))

    if isinstance(data.get("modules"), list):
        for m in data["modules"]:
            if isinstance(m, dict):
                m["supporting_facts"] = _coerce_int_list(m.get("supporting_facts"))
                m.setdefault("capabilities", [])
                m.setdefault("data_sources", [])
                m.setdefault("integrations", [])
                m.setdefault("themes", [])
                m.setdefault("screen_concept", "")
                if m.get("confidence") not in {"high", "medium", "low"}:
                    m["confidence"] = "medium"

    if isinstance(data.get("integrations"), list):
        for i in data["integrations"]:
            if isinstance(i, dict):
                i["supporting_facts"] = _coerce_int_list(i.get("supporting_facts"))

    return data


def _mermaid_for_blueprint(data: Dict[str, Any]) -> str:
    """Render a Mermaid flowchart from the structured blueprint (ported)."""
    def _id(prefix: str, i: int) -> str:
        return f"{prefix}{i}"

    def _safe(s: Any) -> str:
        return str(s).replace('"', r"\"")

    lines = ["flowchart LR"]

    for i, u in enumerate(data.get("primary_users") or []):
        nid = _id("U", i)
        lines.append(f'  {nid}(["👤 {_safe(u.get("role", "User"))}"])')
        lines.append(f"  class {nid} userNode")

    module_ids: List[Tuple[str, dict]] = []
    for i, m in enumerate(data.get("modules") or []):
        nid = _id("M", i)
        themes = m.get("themes") or ["process"]
        dominant = themes[0] if themes else "process"
        label = _safe(m.get("name", f"Module {i}"))
        lines.append(f'  {nid}("{label}")')
        lines.append(f"  class {nid} theme_{dominant}")
        module_ids.append((nid, m))

    data_sources: Dict[str, str] = {}
    for i, m in enumerate(data.get("modules") or []):
        for src in m.get("data_sources") or []:
            key = src.strip()
            if not key or key in data_sources:
                continue
            nid = _id("D", len(data_sources))
            data_sources[key] = nid
            lines.append(f'  {nid}[("📄 {_safe(key)}")]')
            lines.append(f"  class {nid} dataNode")

    integrations: Dict[str, str] = {}
    for integ in data.get("integrations") or []:
        key = (integ.get("name") or "").strip()
        if not key or key in integrations:
            continue
        nid = _id("I", len(integrations))
        integrations[key] = nid
        lines.append(f'  {nid}{{{{"🔌 {_safe(key)}"}}}}')
        lines.append(f"  class {nid} integNode")

    for m in data.get("modules") or []:
        for integ in m.get("integrations") or []:
            key = integ.strip()
            if not key or key in integrations:
                continue
            nid = _id("I", len(integrations))
            integrations[key] = nid
            lines.append(f'  {nid}{{{{"🔌 {_safe(key)}"}}}}')
            lines.append(f"  class {nid} integNode")

    user_ids = [_id("U", i) for i in range(len(data.get("primary_users") or []))]
    for uid in user_ids:
        for mid, _m in module_ids:
            lines.append(f"  {uid} --> {mid}")

    for mid, m in module_ids:
        for src in m.get("data_sources") or []:
            if src in data_sources:
                lines.append(f"  {data_sources[src]} --> {mid}")
        for integ in m.get("integrations") or []:
            if integ in integrations:
                lines.append(f"  {mid} --> {integrations[integ]}")

    lines.extend([
        "  classDef userNode fill:#e0e7ff,stroke:#3730a3,stroke-width:2px,color:#1e1b4b;",
        "  classDef dataNode fill:#ede9fe,stroke:#5b21b6,stroke-width:1.5px,color:#2e1065;",
        "  classDef integNode fill:#f1f5f9,stroke:#475569,stroke-width:1.5px,color:#0f172a;",
        "  classDef theme_process         fill:#dbeafe,stroke:#1e40af,stroke-width:2px,color:#1e3a8a;",
        "  classDef theme_data_location   fill:#ede9fe,stroke:#5b21b6,stroke-width:2px,color:#4c1d95;",
        "  classDef theme_pain_point      fill:#fee2e2,stroke:#991b1b,stroke-width:2px,color:#7f1d1d;",
        "  classDef theme_time_spent      fill:#fef3c7,stroke:#92400e,stroke-width:2px,color:#78350f;",
        "  classDef theme_business_impact fill:#dcfce7,stroke:#065f46,stroke-width:2px,color:#064e3b;",
        "  classDef theme_risk_safety     fill:#fecaca,stroke:#991b1b,stroke-width:2px,color:#7f1d1d;",
        "  classDef theme_labour_cost     fill:#e0e7ff,stroke:#3730a3,stroke-width:2px,color:#312e81;",
    ])
    return "\n".join(lines)


# --------------------------------------------------------------------------- #
# CLI entry point — read ORGAN_INPUT JSON from env or stdin, print result JSON.
# --------------------------------------------------------------------------- #
def _main() -> None:
    import os
    import sys

    raw = os.environ.get("ORGAN_INPUT")
    if not raw:
        raw = sys.stdin.read() if not sys.stdin.isatty() else "{}"
    try:
        payload = json.loads(raw) if raw.strip() else {}
    except json.JSONDecodeError:
        payload = {}
    state = payload.get("state", payload) if isinstance(payload, dict) else {}
    context = payload.get("context", {}) if isinstance(payload, dict) else {}
    print(json.dumps(decide(state, context), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    _main()
