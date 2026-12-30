from __future__ import annotations

import ast
import json
from collections import Counter
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory

import pytest

from orchestra.config.project_config import is_string_mapping, load_toml
from orchestra.tools import Git
from tests.guard_scan import DEFAULT_ROOTS, scan_python

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
TABLE = HERE / "owned_rules.toml"
BASELINE = HERE / "owned_rules_baseline.json"

INACTIVE_STATES = frozenset({"superseded", "withdrawn", "retired", "retracted"})
STAGED_STATES = frozenset({"planned", "in_progress", "done"})
SETTLED_COPY_STATES = frozenset({"planned", "in_progress", "done", "withdrawn"})
LIFECYCLE_FIELD = "lifecycle_state"
COLLECTIONS = (ast.Tuple, ast.List, ast.Set)
REVIEW_CONSTANTS = frozenset({"REVIEW_SUBJECT_SUFFIX", "REVIEW_METHOD"})
Detector = Callable[[ast.Module], Iterator[int]]


class RuleFileError(Exception):
    pass


@dataclass(frozen=True)
class Rule:
    name: str
    owner: str
    description: str


@dataclass(frozen=True)
class Site:
    path: str
    line: int
    text: str


GENERIC_LAYER: dict[str, str] = {
    "corrected-records": "orchestra/canon/",
    "liveness": "orchestra/canon/",
}


def _direct_texts(node: ast.AST) -> set[str]:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return {node.value}
    if isinstance(node, COLLECTIONS):
        return {
            element.value
            for element in node.elts
            if isinstance(element, ast.Constant) and isinstance(element.value, str)
        }
    return set()


def _compared_words(node: ast.AST) -> set[str]:
    if not isinstance(node, ast.Compare):
        return set()
    found: set[str] = set()
    for operand in (node.left, *node.comparators):
        found |= _direct_texts(operand)
    return found


def _mentions_field(node: ast.AST, field: str) -> bool:
    return any(
        (isinstance(child, ast.Constant) and child.value == field)
        or (isinstance(child, ast.Attribute) and child.attr == field)
        for child in ast.walk(node)
    )


def _call_name(node: ast.Call) -> str:
    if isinstance(node.func, ast.Name):
        return node.func.id
    if isinstance(node.func, ast.Attribute):
        return node.func.attr
    return ""


def _state_words(node: ast.AST) -> set[str]:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return {node.value}
    if isinstance(node, COLLECTIONS):
        return _direct_texts(node)
    if isinstance(node, ast.Dict):
        return {
            key.value
            for key in node.keys
            if isinstance(key, ast.Constant) and isinstance(key.value, str)
        }
    return set()


def _pattern_words(node: ast.pattern) -> set[str]:
    if isinstance(node, ast.MatchValue):
        return _direct_texts(node.value)
    if isinstance(node, ast.MatchOr):
        words: set[str] = set()
        for pattern in node.patterns:
            words |= _pattern_words(pattern)
        return words
    return set()


def _inactive_collection(node: ast.AST) -> bool:
    return isinstance(node, COLLECTIONS) and len(_direct_texts(node) & INACTIVE_STATES) >= 2


def _two_inactive_states(node: ast.expr) -> bool:
    return _inactive_collection(node) or (
        isinstance(node, ast.BoolOp) and len(_boolop_inactive_words(node)) >= 2
    )


def _boolop_inactive_words(node: ast.BoolOp) -> set[str]:
    words: set[str] = set()
    for child in ast.walk(node):
        if isinstance(child, ast.Compare):
            for operand in (child.left, *child.comparators):
                words |= _state_words(operand) & INACTIVE_STATES
    return words


def _liveness(tree: ast.Module) -> Iterator[int]:
    for node in ast.walk(tree):
        if (isinstance(node, ast.Name) and node.id == "SUPERSEDED") or (
            isinstance(node, ast.alias) and node.name == "SUPERSEDED"
        ):
            yield node.lineno
        elif isinstance(node, ast.Compare) and _mentions_field(node, LIFECYCLE_FIELD):
            words: set[str] = set()
            for operand in (node.left, *node.comparators):
                words |= _state_words(operand)
            if words & INACTIVE_STATES:
                yield node.lineno
        elif isinstance(node, ast.Match) and _mentions_field(node.subject, LIFECYCLE_FIELD):
            for case in node.cases:
                if _pattern_words(case.pattern) & INACTIVE_STATES:
                    yield case.pattern.lineno
        elif isinstance(node, ast.expr) and _two_inactive_states(node):
            yield node.lineno


def _staged_words(node: ast.expr | ast.pattern) -> set[str]:
    words: set[str] = set()
    if isinstance(node, COLLECTIONS):
        words = _direct_texts(node)
    elif isinstance(node, ast.MatchOr):
        for pattern in node.patterns:
            if isinstance(pattern, ast.MatchValue):
                words |= _direct_texts(pattern.value)
    elif isinstance(node, ast.BoolOp):
        for value in node.values:
            if _mentions_field(value, LIFECYCLE_FIELD):
                words |= _compared_words(value)
    return words & STAGED_STATES


def _word_collection(node: ast.AST) -> set[str] | None:
    if not isinstance(node, COLLECTIONS):
        return None
    words: set[str] = set()
    for element in node.elts:
        if not (isinstance(element, ast.Constant) and isinstance(element.value, str)):
            return None
        words.add(element.value)
    return words


def _settled_copy(node: ast.AST) -> bool:
    words = _word_collection(node)
    return (
        words is not None
        and len(words) >= 2
        and "withdrawn" in words
        and words <= SETTLED_COPY_STATES
    )


def _staged_states(tree: ast.Module) -> Iterator[int]:
    for node in ast.walk(tree):
        if isinstance(node, ast.expr | ast.pattern) and (
            len(_staged_words(node)) >= 2 or _settled_copy(node)
        ):
            yield node.lineno


def _unwrap_strip(node: ast.AST) -> ast.AST:
    while (
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == "strip"
        and not node.args
        and not node.keywords
    ):
        node = node.func.value
    return node


def _reads_signed_by(node: ast.AST) -> bool:
    node = _unwrap_strip(node)
    if isinstance(node, ast.Attribute) and node.attr == "signed_by":
        return True
    if (
        isinstance(node, ast.Subscript)
        and isinstance(node.slice, ast.Constant)
        and node.slice.value == "signed_by"
    ):
        return True
    return (
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == "get"
        and bool(node.args)
        and isinstance(node.args[0], ast.Constant)
        and node.args[0].value == "signed_by"
    )


def _signed_truth(node: ast.AST) -> bool:
    if _reads_signed_by(node):
        return True
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not):
        return _signed_truth(node.operand)
    if isinstance(node, ast.BoolOp):
        return any(_signed_truth(value) for value in node.values)
    return False


def _compares_signed_empty(node: ast.Compare) -> bool:
    operands = (node.left, *node.comparators)
    return any(_reads_signed_by(operand) for operand in operands) and any(
        isinstance(operand, ast.Constant) and operand.value in ("", None) for operand in operands
    )


def _signed(tree: ast.Module) -> Iterator[int]:
    for node in ast.walk(tree):
        if isinstance(node, ast.If | ast.While | ast.IfExp | ast.Assert) and _signed_truth(
            node.test
        ):
            yield node.lineno
        elif isinstance(node, ast.comprehension):
            for condition in node.ifs:
                if _signed_truth(condition):
                    yield condition.lineno
        elif (
            (isinstance(node, ast.BoolOp) and _signed_truth(node))
            or (
                isinstance(node, ast.UnaryOp)
                and isinstance(node.op, ast.Not)
                and _signed_truth(node.operand)
            )
            or (
                isinstance(node, ast.Call)
                and _call_name(node) == "bool"
                and any(_reads_signed_by(arg) for arg in node.args)
            )
            or (isinstance(node, ast.Compare) and _compares_signed_empty(node))
        ):
            yield node.lineno


def _reads_method(node: ast.AST) -> bool:
    if isinstance(node, ast.Name) and node.id == "method":
        return True
    if isinstance(node, ast.Attribute) and node.attr == "method":
        return True
    if (
        isinstance(node, ast.Subscript)
        and isinstance(node.slice, ast.Constant)
        and node.slice.value == "method"
    ):
        return True
    return (
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == "get"
        and bool(node.args)
        and isinstance(node.args[0], ast.Constant)
        and node.args[0].value == "method"
    )


def _compares_method_to_review(node: ast.Compare) -> bool:
    operands = (node.left, *node.comparators)
    return any(_reads_method(operand) for operand in operands) and "review" in _compared_words(node)


def _review_runs(tree: ast.Module) -> Iterator[int]:
    for node in ast.walk(tree):
        if (
            (isinstance(node, ast.Name) and node.id in REVIEW_CONSTANTS)
            or (isinstance(node, ast.Attribute) and node.attr in REVIEW_CONSTANTS)
            or (isinstance(node, ast.alias) and node.name in REVIEW_CONSTANTS)
            or (isinstance(node, ast.Compare) and _compares_method_to_review(node))
            or (isinstance(node, ast.Constant) and node.value == "-review")
            or (
                isinstance(node, ast.JoinedStr)
                and any(
                    isinstance(part, ast.Constant)
                    and isinstance(part.value, str)
                    and part.value.endswith("-review")
                    for part in node.values
                )
            )
        ):
            yield node.lineno


def _landing_place(tree: ast.Module) -> Iterator[int]:
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and _call_name(node) in {"parse_landing", "LandingPlace"}:
            yield node.lineno


def _is_text(node: ast.AST, text: str) -> bool:
    return isinstance(node, ast.Constant) and node.value == text


def _autonomy_default(tree: ast.Module) -> Iterator[int]:
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and node.value == "gated":
            yield node.lineno


def _corrected_records(tree: ast.Module) -> Iterator[int]:
    words = {"corrects", "corrected"}
    readers = {"corrected_targets"}
    for node in ast.walk(tree):
        if (
            (isinstance(node, ast.Constant) and node.value in words)
            or (isinstance(node, ast.Attribute) and node.attr in words | readers)
            or (isinstance(node, ast.Name) and node.id in readers)
        ):
            yield node.lineno


DETECTORS: dict[str, Detector] = {
    "liveness": _liveness,
    "staged-states": _staged_states,
    "signed": _signed,
    "review-runs": _review_runs,
    "landing-place": _landing_place,
    "autonomy-default": _autonomy_default,
    "corrected-records": _corrected_records,
}


def load_rules(path: Path) -> list[Rule]:
    try:
        data = load_toml(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, ValueError) as error:
        raise RuleFileError(f"{path.name}: cannot load rule table: {error}") from error
    if not is_string_mapping(data):
        raise RuleFileError(f"{path.name}: rule table is not a table")
    entries = data.get("rule")
    if not isinstance(entries, list) or not entries:
        raise RuleFileError(f"{path.name}: no [[rule]] entries")
    rules: list[Rule] = []
    for index, entry in enumerate(entries):
        if not isinstance(entry, dict):
            raise RuleFileError(f"{path.name}: rule {index} is not a table")
        fields: dict[str, str] = {}
        for key in ("name", "owner", "description"):
            value = entry.get(key)
            if not isinstance(value, str) or not value.strip() or "\n" in value.strip():
                raise RuleFileError(f"{path.name}: rule {index} needs a one-line {key}")
            fields[key] = value.strip()
        rules.append(Rule(**fields))
    duplicates = sorted(
        name for name, count in Counter(rule.name for rule in rules).items() if count > 1
    )
    if duplicates:
        raise RuleFileError(f"{path.name}: duplicate rules {duplicates}")
    return rules


def _unique_keys(pairs: list[tuple[str, object]]) -> dict[str, object]:
    keys = [key for key, _ in pairs]
    duplicates = sorted({key for key in keys if keys.count(key) > 1})
    if duplicates:
        raise ValueError(f"duplicate keys {duplicates}")
    return dict(pairs)


def load_baseline(path: Path) -> dict[str, dict[str, list[str]]]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=_unique_keys)
    except (OSError, UnicodeDecodeError, json.JSONDecodeError, ValueError) as error:
        raise RuleFileError(f"{path.name}: cannot load baseline: {error}") from error
    if not isinstance(data, dict):
        raise RuleFileError(f"{path.name}: baseline must be an object of rules")
    for rule, files in data.items():
        if not isinstance(files, dict):
            raise RuleFileError(f"{path.name}: rule {rule!r} must map paths to site lines")
        for file, lines in files.items():
            if (
                not isinstance(lines, list)
                or not lines
                or not all(isinstance(line, str) and line.strip() for line in lines)
            ):
                raise RuleFileError(f"{path.name}: {rule}: {file} needs a list of site lines")
    return data


def table_problems(rules: list[Rule]) -> list[str]:
    names = {rule.name for rule in rules}
    problems = [f"rule {name} has no detector" for name in sorted(names - DETECTORS.keys())]
    problems += [f"detector {name} has no table row" for name in sorted(DETECTORS.keys() - names)]
    return problems


class _Unalias(ast.NodeTransformer):
    def __init__(self, names: dict[str, str]) -> None:
        self.names = names

    def visit_Name(self, node: ast.Name) -> ast.Name:
        original = self.names.get(node.id)
        return node if original is None else ast.copy_location(ast.Name(original, node.ctx), node)


def unalias(tree: ast.Module) -> ast.Module:
    """Replace each name bound by `from x import name as alias` with the imported name."""
    names = {
        alias.asname: alias.name
        for node in ast.walk(tree)
        if isinstance(node, ast.ImportFrom)
        for alias in node.names
        if alias.asname
    }
    return _Unalias(names).visit(tree) if names else tree


def find_sites(root: Path, rules: list[Rule]) -> dict[str, list[Site]]:
    owners = {rule.name: rule.owner for rule in rules}
    sites: dict[str, list[Site]] = {rule.name: [] for rule in rules}
    for relative, parsed in scan_python(root, DEFAULT_ROOTS):
        tree = unalias(parsed)
        path = relative.as_posix()
        source = (root / relative).read_text(encoding="utf-8").splitlines()
        for name, owner in owners.items():
            if path == owner or path.startswith(GENERIC_LAYER.get(name, "\0")):
                continue
            sites[name].extend(
                Site(path, line, source[line - 1].strip())
                for line in sorted(set(DETECTORS[name](tree)))
            )
    return sites


def check(root: Path, table: Path, baseline: Path) -> list[str]:
    try:
        rules = load_rules(table)
        allowed = load_baseline(baseline)
    except RuleFileError as error:
        return [str(error)]
    problems = table_problems(rules)
    if problems:
        return problems
    sites = find_sites(root, rules)
    problems = [
        f"baseline names unknown rule {name}" for name in sorted(set(allowed) - sites.keys())
    ]
    for rule in rules:
        remaining = Counter(
            (file, line) for file, lines in allowed.get(rule.name, {}).items() for line in lines
        )
        for site in sites[rule.name]:
            if remaining[(site.path, site.text)] > 0:
                remaining[(site.path, site.text)] -= 1
            else:
                problems.append(
                    f"{site.path}:{site.line}: {rule.name}: {rule.description} (owner: {rule.owner})"
                )
        problems += [
            f"baseline entry {rule.name}: {file}: {line!r} matches no site"
            for (file, line), count in sorted(remaining.items())
            for _ in range(count)
        ]
    return problems


def baseline_of(sites: dict[str, list[Site]]) -> dict[str, dict[str, list[str]]]:
    baseline: dict[str, dict[str, list[str]]] = {}
    for name, found in sorted(sites.items()):
        for site in found:
            baseline.setdefault(name, {}).setdefault(site.path, []).append(site.text)
    return baseline


def _site_count(files: dict[str, list[str]]) -> int:
    return sum(len(lines) for lines in files.values())


def baseline_growth(root: Path, base: str, table: Path, baseline: Path) -> list[str]:
    git = Git(root)
    with TemporaryDirectory() as folder:
        old_table = Path(folder) / table.name
        old_baseline = Path(folder) / baseline.name
        for current, old in ((table, old_table), (baseline, old_baseline)):
            relative = current.relative_to(root).as_posix()
            old.write_text(git.show_text(base, relative), encoding="utf-8")
        old_owners = {rule.name: rule.owner for rule in load_rules(old_table)}
        old_sites = load_baseline(old_baseline)
    sites = load_baseline(baseline)
    problems: list[str] = []
    for rule in load_rules(table):
        before = _site_count(old_sites.get(rule.name, {}))
        after = _site_count(sites.get(rule.name, {}))
        if old_owners.get(rule.name) == rule.owner and after > before:
            problems.append(f"baseline for {rule.name} grows from {before} to {after} entries")
    return problems


def _tree(root: Path, source: str) -> None:
    for folder in DEFAULT_ROOTS:
        (root / folder).mkdir(parents=True, exist_ok=True)
    (root / "orchestra" / "seeded.py").write_text(source, encoding="utf-8")


def _setup(tmp_path: Path, source: str, baseline: str = "{}") -> tuple[Path, Path]:
    _tree(tmp_path, source)
    table = tmp_path / "owned_rules.toml"
    table.write_text(TABLE.read_text(encoding="utf-8"), encoding="utf-8")
    base = tmp_path / "owned_rules_baseline.json"
    base.write_text(baseline, encoding="utf-8")
    return table, base


SEEDS: dict[str, str] = {
    "liveness": "def f(r):\n    return r['lifecycle_state'] not in ('superseded', 'retracted')\n",
    "staged-states": "def f(r):\n    return r['lifecycle_state'] in ('planned', 'in_progress')\n",
    "signed": "def f(run):\n    return bool(run.signed_by)\n",
    "review-runs": "def f(phase):\n    return f'{phase}-review'\n",
    "landing-place": "def f(body):\n    return parse_landing(body)\n",
    "autonomy-default": "def f(effort):\n    return effort.autonomy or 'gated'\n",
    "corrected-records": "def f(record):\n    return record['derived'].get('corrected')\n",
}


def test_owned_rules_pass_on_tree() -> None:
    assert check(REPO, TABLE, BASELINE) == []


def test_baseline_does_not_grow_from_main() -> None:
    base = Git(REPO).merge_base("origin/main", "HEAD")
    assert baseline_growth(REPO, base, TABLE, BASELINE) == []


def test_every_table_rule_has_a_seed() -> None:
    assert sorted(SEEDS) == sorted(rule.name for rule in load_rules(TABLE))


def test_table_rules_name_existing_owners() -> None:
    assert [rule.owner for rule in load_rules(TABLE) if not (REPO / rule.owner).is_file()] == []


@pytest.mark.parametrize("rule", sorted(SEEDS))
def test_seeded_copy_fails_and_names_the_line(tmp_path: Path, rule: str) -> None:
    table, base = _setup(tmp_path, SEEDS[rule])
    problems = check(tmp_path, table, base)
    assert any(p.startswith("orchestra/seeded.py:2: " + rule + ":") for p in problems), problems


@pytest.mark.parametrize("rule", sorted(SEEDS))
def test_baselined_seed_passes(tmp_path: Path, rule: str) -> None:
    table, base = _setup(tmp_path, SEEDS[rule])
    sites = find_sites(tmp_path, load_rules(table))
    base.write_text(json.dumps(baseline_of({rule: sites[rule]})), encoding="utf-8")
    assert check(tmp_path, table, base) == []


@pytest.mark.parametrize("rule", sorted(SEEDS))
def test_owner_module_is_not_scanned(tmp_path: Path, rule: str) -> None:
    table, base = _setup(tmp_path, "")
    owner = next(r.owner for r in load_rules(table) if r.name == rule)
    path = tmp_path / owner
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(SEEDS[rule], encoding="utf-8")
    assert check(tmp_path, table, base) == []


SIGNED_LINE = "return bool(run.signed_by)"


def _signed_baseline(*lines: str) -> str:
    return json.dumps({"signed": {"orchestra/seeded.py": list(lines)}})


def test_baseline_entry_without_site_fails(tmp_path: Path) -> None:
    table, base = _setup(tmp_path, "x = 1\n", _signed_baseline(SIGNED_LINE))
    problems = check(tmp_path, table, base)
    assert problems == [
        f"baseline entry signed: orchestra/seeded.py: {SIGNED_LINE!r} matches no site"
    ]


def test_baseline_entry_listed_twice_for_one_site_fails(tmp_path: Path) -> None:
    table, base = _setup(tmp_path, SEEDS["signed"], _signed_baseline(SIGNED_LINE, SIGNED_LINE))
    assert len(check(tmp_path, table, base)) == 1


def test_baseline_unknown_rule_fails(tmp_path: Path) -> None:
    table, base = _setup(tmp_path, "x = 1\n", '{"nope": {"orchestra/seeded.py": ["x"]}}')
    assert check(tmp_path, table, base) == ["baseline names unknown rule nope"]


def test_new_site_beside_baselined_site_fails(tmp_path: Path) -> None:
    source = SEEDS["signed"] + "\n\n" + "def g(run):\n    return run.signed_by != ''\n"
    table, base = _setup(tmp_path, source, _signed_baseline(SIGNED_LINE))
    problems = check(tmp_path, table, base)
    assert len(problems) == 1
    assert problems[0].startswith("orchestra/seeded.py:6: signed:")


def test_new_site_above_baselined_site_names_the_new_line(tmp_path: Path) -> None:
    source = "def g(run):\n    return run.signed_by != ''\n\n\n" + SEEDS["signed"]
    table, base = _setup(tmp_path, source, _signed_baseline(SIGNED_LINE))
    problems = check(tmp_path, table, base)
    assert len(problems) == 1
    assert problems[0].startswith("orchestra/seeded.py:2: signed:")


def test_replaced_baselined_site_fails(tmp_path: Path) -> None:
    source = "def f(run):\n    return run.signed_by != ''\n"
    table, base = _setup(tmp_path, source, _signed_baseline(SIGNED_LINE))
    problems = check(tmp_path, table, base)
    assert problems[0].startswith("orchestra/seeded.py:2: signed:")
    assert problems[1].startswith("baseline entry signed:")
    assert len(problems) == 2


def test_inactive_state_as_a_dict_key_fails(tmp_path: Path) -> None:
    source = "def f(r):\n    return r['lifecycle_state'] in {'withdrawn': True}\n"
    table, base = _setup(tmp_path, source)
    assert check(tmp_path, table, base)[0].startswith("orchestra/seeded.py:2: liveness:")


def test_match_case_on_an_inactive_state_fails(tmp_path: Path) -> None:
    source = (
        "def f(record):\n"
        "    match record['lifecycle_state']:\n"
        "        case 'withdrawn':\n"
        "            return False\n"
        "    return True\n"
    )
    table, base = _setup(tmp_path, source)
    assert check(tmp_path, table, base)[0].startswith("orchestra/seeded.py:3: liveness:")


@pytest.mark.parametrize(
    ("source", "line"),
    [
        (
            "INACTIVE = frozenset({'withdrawn', 'retired'})\n\n\ndef f(r):\n    return r in INACTIVE\n",
            1,
        ),
        ("from orchestra.canon.index import SUPERSEDED\n", 1),
    ],
)
def test_other_liveness_forms_fail(tmp_path: Path, source: str, line: int) -> None:
    table, base = _setup(tmp_path, source)
    assert check(tmp_path, table, base)[0].startswith(f"orchestra/seeded.py:{line}: liveness:")


def test_match_case_on_a_staged_state_fails(tmp_path: Path) -> None:
    source = (
        "def f(record):\n"
        "    match record['lifecycle_state']:\n"
        "        case 'planned' | 'in_progress':\n"
        "            return True\n"
        "    return False\n"
    )
    table, base = _setup(tmp_path, source)
    assert check(tmp_path, table, base)[0].startswith("orchestra/seeded.py:3: staged-states:")


def test_open_states_spelled_as_two_comparisons_fail(tmp_path: Path) -> None:
    source = (
        "def f(r):\n"
        "    return r['lifecycle_state'] == 'planned' or r['lifecycle_state'] == 'in_progress'\n"
    )
    table, base = _setup(tmp_path, source)
    assert check(tmp_path, table, base)[0].startswith("orchestra/seeded.py:2: staged-states:")


@pytest.mark.parametrize(
    "source",
    [
        "def f(r):\n    return r['lifecycle_state'] == 'done'\n",
        "def f(item):\n    return item.lifecycle_state != 'planned'\n",
        "def f(r):\n    match r['lifecycle_state']:\n        case 'done':\n            return 1\n",
    ],
)
def test_check_for_one_staged_state_passes(tmp_path: Path, source: str) -> None:
    table, base = _setup(tmp_path, source)
    assert check(tmp_path, table, base) == []


def test_default_landing_base_passes(tmp_path: Path) -> None:
    source = (
        "from orchestra.score.planning.phase import DEFAULT_LANDING_BASE\n\n\n"
        "def f(base):\n    return base or DEFAULT_LANDING_BASE\n"
    )
    table, base = _setup(tmp_path, source)
    assert check(tmp_path, table, base) == []


def _committed(root: Path, baseline: str) -> tuple[Path, Path]:
    table, base = _setup(root, "x = 1\n", baseline)
    git = Git(root)
    git.text("init", "-q")
    git.text("add", "-A")
    git.text("-c", "user.name=Test", "-c", "user.email=test@example.com", "commit", "-qm", "base")
    return table, base


def test_added_baseline_entry_fails(tmp_path: Path) -> None:
    table, base = _committed(tmp_path, _signed_baseline("a"))
    base.write_text(_signed_baseline("a", "b"), encoding="utf-8")
    assert baseline_growth(tmp_path, "HEAD", table, base) == [
        "baseline for signed grows from 1 to 2 entries"
    ]


@pytest.mark.parametrize("lines", [("a",), ("c", "b")])
def test_removed_or_reworded_baseline_entry_passes(tmp_path: Path, lines: tuple[str, ...]) -> None:
    table, base = _committed(tmp_path, _signed_baseline("a", "b"))
    base.write_text(_signed_baseline(*lines), encoding="utf-8")
    assert baseline_growth(tmp_path, "HEAD", table, base) == []


@pytest.mark.parametrize("change", ["new rule", "moved rule"])
def test_new_or_moved_rule_may_add_baseline_entries(tmp_path: Path, change: str) -> None:
    table, base = _committed(tmp_path, "{}")
    text = table.read_text(encoding="utf-8")
    if change == "new rule":
        name = "extra"
        text += '\n[[rule]]\nname = "extra"\nowner = "a.py"\ndescription = "d"\n'
    else:
        name = "signed"
        text = text.replace("orchestra/score/workflow/workflow_blockers.py", "orchestra/new.py")
    table.write_text(text, encoding="utf-8")
    base.write_text(json.dumps({name: {"orchestra/seeded.py": ["a"]}}), encoding="utf-8")
    assert baseline_growth(tmp_path, "HEAD", table, base) == []


def test_raw_corrects_relationship_read_fails(tmp_path: Path) -> None:
    source = "def f(record):\n    return record['relationships'].get('corrects', [])\n"
    table, base = _setup(tmp_path, source)
    assert check(tmp_path, table, base)[0].startswith("orchestra/seeded.py:2: corrected-records:")


@pytest.mark.parametrize(
    "source",
    [
        "def f(run):\n    return run.method == head_evidence.REVIEW_METHOD\n",
        "x = 1\nfrom orchestra.x import REVIEW_METHOD as METHOD\n",
    ],
)
def test_qualified_or_aliased_review_constant_fails(tmp_path: Path, source: str) -> None:
    table, base = _setup(tmp_path, source)
    assert check(tmp_path, table, base)[0].startswith("orchestra/seeded.py:2: review-runs:")


def test_aliased_import_is_resolved_before_detection(tmp_path: Path) -> None:
    source = (
        "from orchestra.score.planning.phase import parse_landing as parse\n\n\n"
        "def f(body):\n    return parse(body)\n"
    )
    table, base = _setup(tmp_path, source)
    assert check(tmp_path, table, base)[0].startswith("orchestra/seeded.py:5: landing-place:")


def test_concatenated_review_subject_fails(tmp_path: Path) -> None:
    table, base = _setup(tmp_path, "def f(phase):\n    return phase + '-review'\n")
    assert check(tmp_path, table, base)[0].startswith("orchestra/seeded.py:2: review-runs:")


@pytest.mark.parametrize(
    "source",
    [
        "def f(run):\n    return run.method == 'review'\n",
        "def f(method):\n    return method == 'review'\n",
        "def f(run):\n    return run['method'] == 'review'\n",
        "def f(run):\n    return run.get('method') == 'review'\n",
        "def f(phase):\n    return REVIEW_SUBJECT_SUFFIX\n",
    ],
)
def test_review_run_selection_forms_fail(tmp_path: Path, source: str) -> None:
    table, base = _setup(tmp_path, source)
    assert check(tmp_path, table, base)[0].startswith("orchestra/seeded.py:2: review-runs:")


@pytest.mark.parametrize(
    "source",
    [
        "def f(check):\n    return check.kind == 'review'\n",
        "def f(comment):\n    return comment.kind == 'review'\n",
    ],
)
def test_check_or_comment_kind_review_passes(tmp_path: Path, source: str) -> None:
    table, base = _setup(tmp_path, source)
    assert check(tmp_path, table, base) == []


@pytest.mark.parametrize(
    "source",
    [
        "def f(run):\n    return bool(run.signed_by)\n",
        "def f(run):\n    return not run['signed_by']\n",
        "def f(run):\n    return run.get('signed_by') == ''\n",
        "def f(run):\n    return run.signed_by is None\n",
        "def f(run):\n    return bool(run.signed_by.strip())\n",
        "def f(run):\n    return True if run.signed_by else False\n",
    ],
)
def test_signed_by_value_tests_fail(tmp_path: Path, source: str) -> None:
    table, base = _setup(tmp_path, source)
    assert check(tmp_path, table, base)[0].startswith("orchestra/seeded.py:2: signed:")


@pytest.mark.parametrize(
    "source",
    [
        'def f():\n    return {"signed_by": ""}\n',
        "def f(payload):\n    return payload.get('signed_by')\n",
        "def f(run):\n    return run.signed_by\n",
        "def f(run):\n    return {'signed_by': run.signed_by}\n",
    ],
)
def test_signed_by_write_parse_show_or_copy_passes(tmp_path: Path, source: str) -> None:
    table, base = _setup(tmp_path, source)
    assert check(tmp_path, table, base) == []


@pytest.mark.parametrize(
    "source",
    [
        "def f(record):\n    return record['lifecycle_state'] == 'withdrawn'\n",
        "def f(state):\n    return state == 'withdrawn' or state == 'retired'\n",
        "INACTIVE = ('superseded', 'retracted')\n",
    ],
)
def test_inactive_lifecycle_forms_fail(tmp_path: Path, source: str) -> None:
    table, base = _setup(tmp_path, source)
    line = 1 if source.startswith("INACTIVE") else 2
    assert check(tmp_path, table, base)[0].startswith(f"orchestra/seeded.py:{line}: liveness:")


def test_idea_reason_superseded_passes(tmp_path: Path) -> None:
    table, base = _setup(tmp_path, "def f(reason):\n    return reason == 'superseded'\n")
    assert check(tmp_path, table, base) == []


@pytest.mark.parametrize(
    "source",
    [
        "SETTLED = ('done', 'withdrawn')\n",
        "SETTLED = ('planned', 'withdrawn')\n",
    ],
)
def test_settled_staged_state_copy_fails(tmp_path: Path, source: str) -> None:
    table, base = _setup(tmp_path, source)
    assert check(tmp_path, table, base)[0].startswith("orchestra/seeded.py:1: staged-states:")


@pytest.mark.parametrize(
    "source",
    [
        "TASK_ORDER = ('running', 'ready', 'waiting', 'done', 'withdrawn')\n",
        "STATUS = {'done': 'done', 'withdrawn': 'withdrawn'}\n",
    ],
)
def test_collection_with_other_words_or_mapping_passes(tmp_path: Path, source: str) -> None:
    table, base = _setup(tmp_path, source)
    assert check(tmp_path, table, base) == []


@pytest.mark.parametrize(
    "text",
    [
        '{"signed": {"orchestra/seeded.py": ["stale"]}, "signed": {}}',
        '{"signed": {"orchestra/seeded.py": ["stale"], "orchestra/seeded.py": ["x"]}}',
    ],
)
def test_duplicate_baseline_key_fails(tmp_path: Path, text: str) -> None:
    table, base = _setup(tmp_path, "x = 1\n", text)
    problems = check(tmp_path, table, base)
    assert len(problems) == 1
    assert "duplicate keys" in problems[0]


@pytest.mark.parametrize(
    "source",
    [
        "def f(effort):\n    return 'gated' if effort.autonomy is None else effort.autonomy\n",
        "def f(payload):\n    return payload.get('autonomy', 'gated')\n",
    ],
)
def test_other_autonomy_default_forms_fail(tmp_path: Path, source: str) -> None:
    table, base = _setup(tmp_path, source)
    assert check(tmp_path, table, base)[0].startswith("orchestra/seeded.py:2: autonomy-default:")


@pytest.mark.parametrize("rule", ["corrected-records", "liveness"])
def test_generic_layer_is_not_scanned(tmp_path: Path, rule: str) -> None:
    table, base = _setup(tmp_path, "x = 1\n")
    path = tmp_path / "orchestra" / "canon" / "index.py"
    path.parent.mkdir(parents=True)
    path.write_text(SEEDS[rule], encoding="utf-8")
    assert check(tmp_path, table, base) == []


def test_corrected_targets_call_outside_the_owner_fails(tmp_path: Path) -> None:
    source = "def f(records):\n    return {t for r in records for t in corrected_targets(r)}\n"
    table, base = _setup(tmp_path, source)
    assert check(tmp_path, table, base)[0].startswith("orchestra/seeded.py:2: corrected-records:")


def test_missing_table_fails(tmp_path: Path) -> None:
    table, base = _setup(tmp_path, "x = 1\n")
    table.unlink()
    assert any("cannot load rule table" in p for p in check(tmp_path, table, base))


def test_missing_baseline_fails(tmp_path: Path) -> None:
    table, base = _setup(tmp_path, "x = 1\n")
    base.unlink()
    assert any("cannot load baseline" in p for p in check(tmp_path, table, base))


@pytest.mark.parametrize(
    "text",
    [
        "not toml [",
        "x = 1\n",
        '[[rule]]\nname = "signed"\nowner = "a.py"\n',
        '[[rule]]\nname = "signed"\nowner = "a.py"\ndescription = ""\n',
        '[[rule]]\nname = "signed"\nowner = 3\ndescription = "d"\n',
    ],
)
def test_malformed_table_fails(tmp_path: Path, text: str) -> None:
    table, base = _setup(tmp_path, "x = 1\n")
    table.write_text(text, encoding="utf-8")
    problems = check(tmp_path, table, base)
    assert len(problems) == 1
    assert problems[0].startswith("owned_rules.toml:")


def test_duplicate_table_rule_fails(tmp_path: Path) -> None:
    table, base = _setup(tmp_path, "x = 1\n")
    row = '[[rule]]\nname = "signed"\nowner = "a.py"\ndescription = "d"\n'
    table.write_text(row + row, encoding="utf-8")
    assert "duplicate rules" in check(tmp_path, table, base)[0]


@pytest.mark.parametrize(
    "text",
    ["[1]", "{", '{"signed": 1}', '{"signed": {"a.py": []}}', '{"signed": {"a.py": [1]}}'],
)
def test_malformed_baseline_fails(tmp_path: Path, text: str) -> None:
    table, base = _setup(tmp_path, "x = 1\n", text)
    problems = check(tmp_path, table, base)
    assert len(problems) == 1
    assert problems[0].startswith("owned_rules_baseline.json:")


def test_table_row_without_detector_fails(tmp_path: Path) -> None:
    table, base = _setup(tmp_path, "x = 1\n")
    extra = '\n[[rule]]\nname = "extra"\nowner = "a.py"\ndescription = "d"\n'
    table.write_text(table.read_text(encoding="utf-8") + extra, encoding="utf-8")
    assert check(tmp_path, table, base) == ["rule extra has no detector"]


def test_detector_without_table_row_fails(tmp_path: Path) -> None:
    table, base = _setup(tmp_path, "x = 1\n")
    kept = [r for r in load_rules(table) if r.name != "signed"]
    table.write_text(
        "".join(
            f'[[rule]]\nname = "{r.name}"\nowner = "{r.owner}"\ndescription = "{r.description}"\n\n'
            for r in kept
        ),
        encoding="utf-8",
    )
    assert check(tmp_path, table, base) == ["detector signed has no table row"]
