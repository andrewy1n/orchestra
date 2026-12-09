# Artifact 1: `orchestra.toml` Schema & Verification Plan Contract

This contract defines the configuration extensions in `orchestra/canon/project_config.py` and the pure `resolve_verification_plan(...)` resolver in `orchestra/conductor/verification/`.

---

## 1. Taxonomies

### 1.1 Dimensions (`Dimension`)
What class of defect a verifier or obligation covers:

| Dimension | Plain-English meaning |
|---|---|
| `behavior` | Intended observable outcomes for requirements (`R1..Rn`) |
| `boundary` | Edge cases, empty/malformed inputs, error handling, failure modes |
| `invariant` | Standing system laws (`score:standing-constraint`, data/state integrity) |
| `regression` | Preserving existing behavior, APIs, schemas, and CLI contracts |
| `architecture` | Layering, typing, lint, ownership boundaries, static security rules |
| `integration` | Cross-component composition, real process/DB/browser/packaging fidelity |
| `operational` | Determinism, flake detection, performance/resource bounds |
| `meta` | Quality and trustworthiness of the checks themselves (M1–M6) |

### 1.2 Fidelity (`Fidelity`)
How close to real execution the evidence is:
`static | unit | boundary | system | installed | judgment`

### 1.3 Disposition (`Disposition`)
How an obligation affects workflow progression:

| Disposition | Inner loop (edit/commit/task) | Ready-to-Merge Gate | Proof Packet placement |
|---|---|---|---|
| `block` | Runs only if `scope == "task"` | Must pass at `HEAD` (Draft PR still allowed) | `## Verified (Block)` (or failure list) |
| `surface` | Never blocks | Never blocks | `## Surface (Human Eyes)` (only when non-empty delta/gap) |
| `advise` | Never blocks | Never blocks | `## Advisory` |

---

## 2. `orchestra.toml` Extensions

### 2.1 `[checks.<id>]` additions
Existing fields (`kind`, `command`, `plugin`, `cwd`, `timeout`, `gate`, `scope`, `deterministic`, `retries`, `sarif`, `ok_exit_codes`) stay supported.

New optional fields on `[checks.<id>]`:
- `dimension`: one of `Dimension` (optional; inferred from `kind` when omitted)
- `fidelity`: one of `Fidelity` (optional; inferred from `kind` when omitted)
- `disposition`: `"block" | "surface" | "advise"` (optional; supersedes `gate` when both are considered; if omitted, inferred from `gate` / level gate)
- `surfaces`: list of component/interface names (optional; complements file-glob `scope`)

**Backward-compatibility inference table** (when a repo uses an existing `orchestra.toml` without the new fields):

| Legacy `kind` / `gate` | Inferred `dimension` | Inferred `fidelity` | Inferred `disposition` |
|---|---|---|---|
| `kind = "static"` | `"architecture"` | `"static"` | `gate` (`"block"` or `"advise"`) |
| `kind = "dynamic"` | `"regression"` | `"unit"` | `gate` (`"block"` or `"advise"`) |
| `kind = "review"` | `"behavior"` | `"judgment"` | `gate` (`"block"` or `"advise"`) |
| `kind = "human"` | `"behavior"` | `"judgment"` | `gate` (`"block"` or `"advise"`); `"block"` when no `gate` is set |

Validation rules:
- Unknown `dimension`, `fidelity`, or `disposition` raises `ProjectConfigError`.
- Setting both `disposition` and conflicting `gate` on the same check raises `ProjectConfigError`.

### 2.2 `[verification.trust_surface]`

```toml
[verification.trust_surface]
paths = [
  "orchestra.toml",
  "pyproject.toml",
  ".semgrep/**",
  ".tuner/baselines/**",
  ".tuner/allowed_signers",
  ".github/workflows/**",
]
```

Rules:
- `paths` is a list of repo-relative glob patterns (reusing `path_match` glob semantics).
- Always evaluated by reading `[verification.trust_surface].paths` from **`base`** (e.g., `merge-base(base, HEAD)`), never from `HEAD` alone, plus always treating `orchestra.toml` itself as part of the trust surface even if omitted.
- If `[verification.trust_surface]` is absent, default `paths = ("orchestra.toml",)`.

### 2.3 `[verification.domains.<domain>]`
Built-in domain profiles (can be overridden per repo in `orchestra.toml`):

| Domain | Default `expected_dimensions` | Notes |
|---|---|---|
| `general` | `("behavior", "regression", "architecture")` | Baseline |
| `api-data` | `("behavior", "boundary", "regression", "architecture")` | Expects malformed/empty/compatibility coverage |
| `guard-security` | `("behavior", "boundary", "invariant", "architecture", "meta")` | Expects negative cases, invariants, and meta checks |
| `refactor` | `("regression", "architecture", "integration")` | Behavior preservation; skips hunk-revert meta check |
| `ui` | `("behavior", "integration", "architecture")` | Expects frontend check/build/e2e or component boundary |

### 2.4 `[levels.*]` Role
`[levels.*]` remains unchanged as the **scheduler**: trigger (`task-close`, `phase-verify`, `land`, `post-merge`, `schedule`), `budget`, `checks`, optional default `gate`, and `area` for post-merge/schedule.
- `edit` and `commit` hooks are no longer required for gate protection.

---

## 3. Data Types for the Derived Verification Plan

```python
Dimension = Literal[
    "behavior",
    "boundary",
    "invariant",
    "regression",
    "architecture",
    "integration",
    "operational",
    "meta",
]
Fidelity = Literal["static", "unit", "boundary", "system", "installed", "judgment"]
Disposition = Literal["block", "surface", "advise"]
ObligationScope = Literal["task", "phase", "post-merge"]
ObligationSource = Literal[
    "blueprint",
    "domain-profile",
    "standing-constraint",
    "catalog",
    "trust-surface",
]
ObligationStatus = Literal["passed", "failed", "unbacked", "not-run", "flagged"]


@dataclass(frozen=True)
class Obligation:
    id: str
    title: str
    dimension: Dimension
    fidelity: Fidelity | None
    scope: ObligationScope
    disposition: Disposition
    source: ObligationSource
    verifiers: tuple[str, ...]      # check ids or criterion ids; empty => unbacked
    status: ObligationStatus
    evidence_ids: tuple[str, ...] = ()
    detail: str = ""


@dataclass(frozen=True)
class VerificationPlan:
    phase: str
    domain: str
    kind: str                       # deliver | repair | evaluate | incidental
    head: str
    base: str
    changed_paths: tuple[str, ...]
    obligations: tuple[Obligation, ...]
    trust_surface_hits: tuple[str, ...] = ()

    @property
    def blocking(self) -> tuple[Obligation, ...]: ...
    @property
    def surfaced(self) -> tuple[Obligation, ...]: ...
    @property
    def advisory(self) -> tuple[Obligation, ...]: ...
    @property
    def unbacked(self) -> tuple[Obligation, ...]: ...
```

---

## 4. Pure Resolver Algorithm: `resolve_verification_plan(...)`

Inputs (all pre-loaded, zero I/O inside the resolver):
- `config: ProjectConfig` (from `HEAD` for check commands, plus `base_trust_paths` loaded from `base`)
- `records: Sequence[Record]` (Canon snapshot)
- `phase: Phase`
- `blueprint: Blueprint | None`
- `changed_paths: Sequence[str]` (diff `base..head` for phase, or task diff for task)
- `head: str`, `base: str`
- `scope: Literal["task", "phase"]`

Resolution steps:

1. **Map touched surfaces:**
   - Match `changed_paths` against `composer:component.module_prefixes` to identify touched components and their `area`s, and against `composer:interface.connects` for connected interfaces.
2. **Attach catalog checks for the active trigger (`task-close` or `phase-verify`):**
   - Select checks bound to the trigger via `select_checks(...)`, filtering by `scope` globs against `changed_paths` (empty `scope` applies to all changes).
   - Respect active verified `tuner:quarantine` records (downgrading a quarantined check's effective disposition to `"advise"`).
   - Emit one `Obligation` per selected check (`source="catalog"`, `id=f"check:{check.id}"`).
3. **Attach Blueprint requirements (`scope == "phase"` or task's listed requirements for `scope == "task"`):**
   - For each requirement `R1..Rn`, emit `id=f"req:{req_id}"`, `dimension="behavior"`, `disposition="block"`, `source="blueprint"`.
   - Backed by passing test/review evidence at `HEAD` (at phase scope, satisfied when blocking dynamic tests + blocking `review` pass at `HEAD` without findings against that requirement; at task scope, satisfied by task-local passing check).
4. **Attach active `score:standing-constraint` invariants (`scope == "phase"`):**
   - Collect all active, non-retired `score:standing-constraint` records whose `id` is listed in `blueprint.standing_constraints` OR whose `area` / `targets` match a touched component/interface.
   - Emit `id=f"inv:{constraint.name}"`, `dimension="invariant"`, `disposition="block"`, `source="standing-constraint"`.
   - If `constraint.check` matches a configured check id in `orchestra.toml`, bind `verifiers=(constraint.check,)`; otherwise bind to its executable criterion id (`standing-constraint:<id>`). If neither ran at `HEAD`, status is `"not-run"` (or `"unbacked"` if non-executable, surfacing to the Reviewer).
5. **Check Domain Profile expectations (`scope == "phase"`):**
   - Look up `expected_dimensions` for `blueprint.domain` (default `"general"`).
   - For any expected dimension that has **zero** backing verifiers in steps 2–4 (e.g., `api-data` with no `boundary` check or `guard-security` with no `meta` check), emit an **unbacked** obligation:
     - `id=f"domain:{domain}:{dimension}"`
     - `disposition="surface"` (never blocks!)
     - `verifiers=()`
     - `status="unbacked"`
     - `detail=f"domain {domain!r} expects {dimension!r} verification, but no configured verifier covers it"`
6. **Attach Trust-Surface delta (`scope == "phase"`):**
   - Match `changed_paths` against `base_trust_paths`.
   - For each matched path, emit `id=f"trust:{path}"`, `dimension="meta"`, `disposition="surface"`, `source="trust-surface"`, `status="flagged"`.
7. **Evaluate status from `EvidenceIndex` at `HEAD`:**
   - Bind each obligation to its latest valid `tuner:check-run` at `HEAD` (reusing `head_evidence`), computing `passed | failed | not-run | flagged | unbacked`.
   - Apply domain/kind disposition escalation: e.g., `meta-base-replay` escalates from `surface` to `block` when `kind == "repair"` and a new/changed test passes on `base`.

## 5. CLI & View Exposure

- `orchestra view verification --phase <phase-slug> [--json]` renders the derived `VerificationPlan` grouped by disposition (`Block`, `Surface`, `Advisory`) and dimension, showing every obligation's backing verifier and status at `HEAD`.
- Must stay read-only (writes no files or Canon records).
