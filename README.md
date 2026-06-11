# organ-system-blueprint (v2)

A **pure decision organ** that synthesises a *system blueprint* from discovery
interview facts. Extracted from discovery-engine
`app/services/system_blueprint.py`.

> **Why v2?** The first cut (`organ-system-blueprint`) imported the `anthropic`
> SDK, read `ANTHROPIC_API_KEY`, and made a live Claude API call inside
> `decide()`. That violates the pure-organ contract — an organ must be
> **stdlib-only, deterministic, and side-effect-free** (no network, no env, no
> DB). Its CI was "green" only because the purity gate had been removed. v2 is a
> clean re-extraction: the deterministic synthesis + the verbatim-ported
> `_normalise_blueprint` / `_mermaid_for_blueprint` helpers, and a conformance
> workflow that **enforces** stdlib-only purity (`anthropic`/`openai`/`requests`/
> `flask`/… are hard-rejected).

## Contract

```python
from organ import decide

result = decide(state, context)
# result == {"output": {...}, "rationale": "...", "self_metric": {"confidence": 0.0-1.0, ...}}
```

`decide(state, context)` is pure: same input → same output, no I/O.

### Input `state`

```json
{
  "tenant_name": "AV Dawson",
  "tenant_description": "Port operations and bulk materials handling",
  "facts": [
    {
      "interview_id": 2,
      "fact": "Chasing expiring LOLER inspections wastes 3 weeks a year",
      "theme": "pain_point",
      "confidence": "high",
      "source_role": "Operations Manager",
      "numbers": "3 weeks"
    }
  ]
}
```

`theme` is one of the seven discovery themes:
`process`, `data_location`, `pain_point`, `time_spent`, `business_impact`,
`risk_safety`, `labour_cost`. Unknown themes coerce to `process`.
`confidence` ∈ `{high, medium, low}` (defaults to `medium`).

### Input `context` (all optional)

| key | meaning | default |
|-----|---------|---------|
| `min_facts_per_module` | drop themes with fewer supporting facts than this | `1` |
| `theme_labels` | override the generated module name per theme | built-in labels |

### Output `output`

```json
{
  "elevator_pitch": "...",
  "problem_statement": "...",
  "primary_users":  [{"role": "...", "what_they_need": "...", "evidence_facts": [int]}],
  "modules":        [{"name", "purpose", "capabilities", "data_sources",
                      "integrations", "supporting_facts", "confidence",
                      "themes", "screen_concept"}],
  "integrations":   [{"name": "...", "purpose": "...", "supporting_facts": [int]}],
  "risks_and_gaps": [{"risk": "...", "why": "...", "mitigation": "..."}],
  "mermaid": "flowchart LR ..."
}
```

## How the synthesis works (deterministic)

1. **Facts → modules**: group facts by discovery theme; one module per theme
   (subject to `min_facts_per_module`). Each module cites its facts by
   `interview_id` — the source's "every module must cite a fact" rule.
2. **Facts → primary users**: group by `source_role`; pick the strongest fact
   as the stated need.
3. **Facts → integrations**: keyword-detect named systems (SAP, Navis, Gmail,
   Sage, …) in fact text. *Only systems explicitly mentioned surface* — the
   source's "never invent systems" rule.
4. **Facts → data sources**: regex out filenames (`*.xlsx`, `*.csv`, …) and
   quoted names.
5. **Risks**: `pain_point` + `risk_safety` facts become `risks_and_gaps`.
6. **Mermaid**: rendered server-side from the structured blueprint (ported
   verbatim from the source — node IDs/escaping/shapes guaranteed to parse).
7. **Confidence**: scales with fact volume, theme coverage, and high-confidence
   fact fraction.

## Run it

```bash
# CLI: feed JSON via env or stdin
ORGAN_INPUT="$(cat samples/simple_blueprint.json)" python organ.py
cat samples/complex_blueprint.json | python organ.py

# Digest across all samples
python samples/usage_example.py

# Tests + contract
python -m pytest test_organ.py -v
python check_contract.py

# Port contract (connection standard)
python check_ports.py
```

## Ports (connection standard)

`ports.json` declares this organ's wiring contract per the orchestrator
connection standard:

| Direction | Name | Type | Required |
|-----------|------|------|----------|
| input  | `facts`              | `array`  | yes |
| input  | `tenant_name`        | `string` | no  |
| input  | `tenant_description` | `string` | no  |
| output | `elevator_pitch`     | `string` | — |
| output | `problem_statement`  | `string` | — |
| output | `primary_users`      | `array`  | — |
| output | `modules`            | `array`  | — |
| output | `integrations`       | `array`  | — |
| output | `risks_and_gaps`     | `array`  | — |
| output | `mermaid`            | `string` | — |

`inputs` are the top-level keys `decide()` reads from `state`; `outputs` are
the top-level keys it writes under `output`. The optional `context` keys
(`theme_labels`, `min_facts_per_module`) are tuning knobs, not state inputs,
and are intentionally not declared as ports.

Each `type` must be a key in `types.json` — the connection-standard type
vocabulary. `check_ports.py` (wired into CI) asserts that `ports.json` parses,
that every declared type exists in the vocabulary, and that `decide()` actually
reads every declared input from `state` and writes exactly the declared output
names under `output`.

> **Vocabulary note.** `types.json` here is a **local mirror** of the
> orchestrator connection standard. At authoring time the canonical
> `Data-Flow-Advisory/orchestrator@feat/drift-gate/types.json` was unreachable
> to the build (HTTP 404 / no read access), so a conservative JSON-primitive
> vocabulary (`string`/`integer`/`number`/`boolean`/`object`/`array`) was
> vendored to keep the conformance check self-contained and green. **Reconcile
> the type names with the canonical orchestrator `types.json` once it is
> readable** — if a canonical name differs, update `types.json` and `ports.json`
> in lockstep. No new type was needed: `string` covers the text/diagram outputs
> and `array` covers the list outputs.

## Purity guarantees (enforced in CI)

- `decide(state, context)` signature
- stdlib-only — `anthropic`/`openai`/`requests`/`flask`/`sqlalchemy`/… rejected
- fail-safe on empty/malformed state (valid skeleton, low confidence)
- deterministic (same input → identical output)
- contract holds on every `samples/*.json`

Conforms to the orchestrator `CONTRACT.md` pure-organ shape.
