import json
from pathlib import Path

import pytest

WORKTREE = Path(__file__).resolve().parents[2]
OWN = {"score", "conductor", "tuner", "composer"}
NAMESPACES = OWN
LIFECYCLES = {"current", "staged", "event", "question", "claim", "retirable"}
MODULE_KEYS = {"namespace", "version", "types", "migrations", "enums", "retired_types"}
TYPE_KEYS = {
    "purpose",
    "lifecycle",
    "fields",
    "sections",
    "supersede_only",
    "superseded_section_aliases",
}
FIELD_KEYS = {
    "type",
    "enum",
    "enum_ref",
    "ref",
    "list",
    "pin",
    "optional",
    "allow_empty",
    "optional_when_superseded",
    "retired_enum",
}
SCALARS = {"string", "integer", "number", "boolean", "content"}


def _module_paths():
    return {
        "score": WORKTREE / "orchestra" / "score" / "schemas" / "score.json",
        "conductor": WORKTREE / "orchestra" / "conductor" / "schemas" / "conductor.json",
        "tuner": WORKTREE / "orchestra" / "tuner" / "schemas" / "tuner.json",
        "composer": WORKTREE / "orchestra" / "composer" / "schemas" / "composer.json",
    }


def _load():
    return {ns: json.loads(p.read_text()) for ns, p in _module_paths().items() if p.exists()}


def _forms(field):
    yield field
    if "list" in field:
        yield from _forms(field["list"])


def _targets(field):
    for form in _forms(field):
        target = form.get("ref")
        if target is not None:
            yield from [target] if isinstance(target, str) else target


@pytest.fixture(scope="module")
def modules():
    return _load()


def test_own_modules_exist(modules):
    assert set(modules) >= OWN


def test_module_shape(modules):
    for ns, mod in modules.items():
        assert set(mod) <= MODULE_KEYS
        assert mod["namespace"] == ns
        assert mod["types"]
        if "retired_types" in mod:
            retired = mod["retired_types"]
            assert isinstance(retired, list), ns
            assert all(isinstance(name, str) for name in retired), ns
            assert len(retired) == len(set(retired)), ns
            assert set(retired) <= set(mod["types"]), ns
        for name, t in mod["types"].items():
            assert set(t) <= TYPE_KEYS, name
            assert {"purpose", "lifecycle", "fields"} <= set(t), name
            assert t["purpose"], name
            assert isinstance(t["fields"], dict), name
            assert all(isinstance(s, str) for s in t.get("sections", [])), name


def test_every_lifecycle_is_built_in(modules):
    for mod in modules.values():
        for name, t in mod["types"].items():
            assert t["lifecycle"] in LIFECYCLES, name


def test_field_forms_are_valid(modules):
    for mod in modules.values():
        for tname, t in mod["types"].items():
            for fname, field in t["fields"].items():
                where = f"{tname}.{fname}"
                assert set(field) <= FIELD_KEYS, where
                forms = list(_forms(field))
                leaf = forms[-1]
                kinds = [k for k in ("type", "enum", "enum_ref", "ref") if k in leaf]
                assert len(kinds) == 1, where
                if "type" in leaf:
                    assert leaf["type"] in SCALARS, where
                if "enum" in leaf:
                    assert leaf["enum"] and all(isinstance(v, str) for v in leaf["enum"]), where
                if "retired_enum" in field:
                    assert "enum" in field, where
                    retired = field["retired_enum"]
                    assert retired and all(isinstance(v, str) for v in retired), where
                    assert set(retired).isdisjoint(field["enum"]), where
                if "enum_ref" in leaf:
                    assert leaf["enum_ref"] in mod.get("enums", {}), where
                if "pin" in field:
                    assert "ref" in leaf, where


def test_staged_types_do_not_declare_depends_on(modules):
    for mod in modules.values():
        for name, t in mod["types"].items():
            assert "depends_on" not in t["fields"], name


def test_ref_targets_are_known_types(modules):
    known = {
        f"{ns}:{name}": mod["types"][name] for ns, mod in modules.items() for name in mod["types"]
    }
    for mod in modules.values():
        for tname, t in mod["types"].items():
            for fname, field in t["fields"].items():
                for target in _targets(field):
                    ns, _, _ = target.partition(":")
                    assert ns in NAMESPACES, f"{tname}.{fname} -> {target}"
                    if ns in modules:
                        assert target in known, f"{tname}.{fname} -> {target}"
