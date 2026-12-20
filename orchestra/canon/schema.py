"""Schema modules: parsing, validation, and the set of types a store accepts."""

from __future__ import annotations

import json
import re
from collections.abc import Collection
from dataclasses import dataclass
from dataclasses import field as dataclass_field
from pathlib import Path

from orchestra.canon.backend import Backend, open_backend
from orchestra.canon.content import CONTENT_TYPE
from orchestra.canon.errors import StoreError
from orchestra.canon.lifecycle import LIFECYCLES, Lifecycle
from orchestra.canon.types import JsonObject, JsonValue, get_list, get_object, get_string

NAME = re.compile(r"^[a-z][a-z0-9-]*$")
QUALIFIED = re.compile(r"^[a-z][a-z0-9-]*:[a-z][a-z0-9-]*$")
FIELD_NAME = re.compile(r"^[a-z_][a-z0-9_]*$")
SEMVER = re.compile(r"^(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)$")
MODULE_KEYS = {"namespace", "version", "types", "migrations", "enums", "retired_types"}
TYPE_KEYS = {
    "purpose",
    "lifecycle",
    "fields",
    "sections",
    "supersede_only",
    "superseded_section_aliases",
}
SCALARS = ("string", "integer", "number", "boolean")
MIGRATION_KEYS = {"from", "to", "rename_type", "rename_field", "map_enum", "drop_field"}
DEPENDS_ON = "depends_on"


class SchemaError(StoreError):
    pass


@dataclass(frozen=True)
class TypeDef:
    record_type: str
    purpose: str
    lifecycle: Lifecycle
    fields: dict[str, JsonObject]
    sections: tuple[str, ...]
    supersede_only: bool = False
    retired: bool = False
    superseded_section_aliases: dict[str, str] = dataclass_field(default_factory=dict)

    @property
    def content_fields(self) -> tuple[str, ...]:
        return tuple(key for key, form in self.fields.items() if form.get("type") == CONTENT_TYPE)

    @property
    def namespace(self) -> str:
        return self.record_type.split(":", 1)[0]


def major(version: str) -> int:
    return int(version.split(".", 1)[0])


def _form_kind(form: JsonObject, where: str) -> str:
    kinds = [key for key in ("type", "enum", "enum_ref", "ref", "list") if key in form]
    if len(kinds) != 1:
        raise SchemaError(f"{where}: a field needs exactly one of type, enum, enum_ref, ref, list")
    return kinds[0]


def check_enums(enums: JsonValue, where: str) -> dict[str, list[str]]:
    enum_map = get_object({"enums": enums}, "enums")
    if enum_map is None:
        raise SchemaError(f"{where}: enums must be an object")
    checked: dict[str, list[str]] = {}
    for name in enum_map:
        values = get_list(enum_map, name)
        if not NAME.match(name):
            raise SchemaError(f"{where}: enum name {name!r} must be a lowercase slug")
        if (
            values is None
            or not values
            or not all(isinstance(item, str) and item for item in values)
            or len(set(values)) != len(values)
        ):
            raise SchemaError(
                f"{where}: enum {name!r} must be a non-empty list of distinct strings"
            )
        checked[name] = [item for item in values if isinstance(item, str)]
    return checked


def check_form(form: JsonValue, where: str, *, top: bool, enums: Collection[str] = ()) -> None:
    form_object = get_object({"form": form}, "form")
    if form_object is None:
        raise SchemaError(f"{where}: a field must be an object")
    kind = _form_kind(form_object, where)
    allowed: set[str] = {kind}
    if top:
        allowed.update(("optional", "optional_when_superseded"))
    if kind == "ref":
        allowed.add("pin")
    if top and kind in ("ref", "enum", "enum_ref"):
        allowed.add("allow_empty")
    if kind == "enum" and top:
        allowed.add("retired_enum")
    unknown = sorted(set(form_object) - allowed)
    if unknown:
        raise SchemaError(f"{where}: unknown keys {unknown}")
    if "optional" in form_object and not isinstance(form_object["optional"], bool):
        raise SchemaError(f"{where}: optional must be a boolean")
    if "optional_when_superseded" in form_object and not isinstance(
        form_object["optional_when_superseded"], bool
    ):
        raise SchemaError(f"{where}: optional_when_superseded must be a boolean")
    if "allow_empty" in form_object:
        if not isinstance(form_object["allow_empty"], bool):
            raise SchemaError(f"{where}: allow_empty must be a boolean")
        if kind == "ref" and "optional" in form_object:
            raise SchemaError(f"{where}: allow_empty cannot be combined with optional")
        if kind == "ref" and "optional_when_superseded" in form_object:
            raise SchemaError(
                f"{where}: allow_empty cannot be combined with optional_when_superseded"
            )
    if "pin" in form_object and not isinstance(form_object["pin"], bool):
        raise SchemaError(f"{where}: pin must be a boolean")
    value = form_object[kind]
    if kind == "type":
        types = (*SCALARS, CONTENT_TYPE) if top else SCALARS
        if value not in types:
            raise SchemaError(f"{where}: type must be one of {list(types)}")
    elif kind == "enum":
        enum_values = _enum_entries(form_object, "enum", where)
        if "retired_enum" in form_object:
            retired = _enum_entries(form_object, "retired_enum", where)
            if set(retired).intersection(enum_values):
                raise SchemaError(f"{where}: enum and retired_enum must be disjoint")
    elif kind == "enum_ref":
        if value not in enums:
            raise SchemaError(f"{where}: enum_ref {value!r} is not declared in enums")
    elif kind == "ref":
        targets = get_list({"value": value}, "value") or [value]
        if not targets or not all(isinstance(t, str) and QUALIFIED.match(t) for t in targets):
            raise SchemaError(f"{where}: ref must be '<ns>:<type>' or a list of them")
    else:
        check_form(value, f"{where}[]", top=False, enums=enums)


def _enum_entries(form: JsonObject, key: str, where: str) -> list[JsonValue]:
    values = get_list(form, key)
    if (
        not values
        or not all(isinstance(item, str) and item for item in values)
        or len(set(values)) != len(values)
    ):
        raise SchemaError(f"{where}: {key} must be a non-empty list of distinct strings")
    return values


def check_migrations(migrations: JsonValue, where: str) -> list[JsonObject]:
    migration_list = get_list({"migrations": migrations}, "migrations")
    if migration_list is None:
        raise SchemaError(f"{where}: migrations must be a list")
    for index, raw_step in enumerate(migration_list):
        label = f"{where}[{index}]"
        step = get_object({"step": raw_step}, "step")
        if step is None:
            raise SchemaError(f"{label}: a migration must be an object")
        unknown = sorted(set(step) - MIGRATION_KEYS)
        if unknown:
            raise SchemaError(f"{label}: unknown keys {unknown}")
        for key in ("from", "to"):
            version = get_string(step, key)
            if version is None or not version.isdigit():
                raise SchemaError(f"{label}: {key} must be a major version string")
        from_version = get_string(step, "from")
        to_version = get_string(step, "to")
        if from_version is None or to_version is None:
            raise SchemaError(f"{label}: from and to must be major version strings")
        if int(to_version) <= int(from_version):
            raise SchemaError(f"{label}: to must be greater than from")
        renames = step.get("rename_type", {})
        rename_types = get_object({"renames": renames}, "renames")
        if rename_types is None or not all(
            isinstance(k, str)  # pyright: ignore[reportUnnecessaryIsInstance]  # Direct callers may supply non-JSON mapping keys.
            and QUALIFIED.match(k)
            and isinstance(v, str)
            and QUALIFIED.match(v)
            for k, v in rename_types.items()
        ):
            raise SchemaError(f"{label}: rename_type maps '<ns>:<type>' to '<ns>:<type>'")
        fields = step.get("rename_field", {})
        rename_fields = get_object({"fields": fields}, "fields")
        if rename_fields is None or not all(
            isinstance(k, str)  # pyright: ignore[reportUnnecessaryIsInstance]  # Direct callers may supply non-JSON mapping keys.
            and QUALIFIED.match(k)
            and (field_map := get_object({"field_map": v}, "field_map")) is not None
            and all(
                isinstance(a, str)  # pyright: ignore[reportUnnecessaryIsInstance]  # Direct callers may supply non-JSON mapping keys.
                and isinstance(b, str)
                for a, b in field_map.items()
            )
            for k, v in rename_fields.items()
        ):
            raise SchemaError(f"{label}: rename_field maps a type to {{old: new}}")
        enums = step.get("map_enum", {})
        enum_maps = get_object({"enums": enums}, "enums")
        if enum_maps is None or not all(
            isinstance(k, str)  # pyright: ignore[reportUnnecessaryIsInstance]  # Direct callers may supply non-JSON mapping keys.
            and QUALIFIED.match(k.split(".", 1)[0])
            and "." in k
            and (enum_map := get_object({"enum_map": v}, "enum_map")) is not None
            and all(
                isinstance(a, str)  # pyright: ignore[reportUnnecessaryIsInstance]  # Direct callers may supply non-JSON mapping keys.
                and isinstance(b, str)
                for a, b in enum_map.items()
            )
            for k, v in enum_maps.items()
        ):
            raise SchemaError(f"{label}: map_enum maps '<type>.<field>' to {{old: new}}")
        drops = step.get("drop_field", {})
        drop_fields = get_object({"drops": drops}, "drops")
        if drop_fields is None or not all(
            isinstance(k, str)  # pyright: ignore[reportUnnecessaryIsInstance]  # Direct callers may supply non-JSON mapping keys.
            and QUALIFIED.match(k)
            and (names := get_list({"names": v}, "names")) is not None
            and all(isinstance(name, str) for name in names)
            for k, v in drop_fields.items()
        ):
            raise SchemaError(f"{label}: drop_field maps a type to [field, ...]")
    return migration_list  # pyright: ignore[reportReturnType]  # Each migration was validated above.


def validate_module(data: JsonValue, source: str = "module") -> JsonObject:
    module = get_object({"module": data}, "module")
    if module is None:
        raise SchemaError(f"{source}: a module must be a JSON object")
    unknown = sorted(set(module) - MODULE_KEYS)
    if unknown:
        raise SchemaError(f"{source}: unknown keys {unknown}")
    namespace = get_string(module, "namespace")
    if not isinstance(namespace, str) or not NAME.match(namespace):
        raise SchemaError(f"{source}: namespace must be a lowercase slug")
    version = get_string(module, "version")
    if not isinstance(version, str) or not SEMVER.match(version):
        raise SchemaError(f"{source}: version must be MAJOR.MINOR.PATCH")
    types = get_object(module, "types")
    if types is None:
        raise SchemaError(f"{source}: types must be an object")
    enums = check_enums(module.get("enums", {}), f"{source}: enums")
    for name in types:
        where = f"{source}: {namespace}:{name}"
        if not isinstance(name, str) or not NAME.match(name):  # pyright: ignore[reportUnnecessaryIsInstance]  # Direct callers may supply non-JSON mapping keys.
            raise SchemaError(f"{source}: type name {name!r} must be a lowercase slug")
        type_spec = get_object(types, name)
        if type_spec is None:
            raise SchemaError(f"{where}: a type must be an object")
        unknown = sorted(set(type_spec) - TYPE_KEYS)
        if unknown:
            raise SchemaError(f"{where}: unknown keys {unknown}")
        purpose = get_string(type_spec, "purpose")
        if purpose is None or not purpose.strip():
            raise SchemaError(f"{where}: purpose is required")
        lifecycle_value = type_spec.get("lifecycle")
        if lifecycle_value not in LIFECYCLES:
            raise SchemaError(f"{where}: lifecycle must be one of {sorted(LIFECYCLES)}")
        lifecycle_name = get_string(type_spec, "lifecycle")
        if lifecycle_name is None:
            raise SchemaError(f"{where}: lifecycle must be one of {sorted(LIFECYCLES)}")
        if "supersede_only" in type_spec and not isinstance(type_spec["supersede_only"], bool):
            raise SchemaError(f"{where}: supersede_only must be a boolean")
        fields = get_object(type_spec, "fields")
        if fields is None:
            raise SchemaError(f"{where}: fields is required and must be an object")
        for field, form in fields.items():
            if not isinstance(field, str) or not FIELD_NAME.match(field):  # pyright: ignore[reportUnnecessaryIsInstance]  # Direct callers may supply non-JSON mapping keys.
                raise SchemaError(f"{where}: field name {field!r} is invalid")
            if field == DEPENDS_ON and lifecycle_name == "staged":
                raise SchemaError(f"{where}: depends_on is built in for staged types")
            check_form(form, f"{where}.{field}", top=True, enums=enums)
        sections = get_list(type_spec, "sections")
        if "sections" in type_spec and (
            sections is None or not all(isinstance(s, str) and s for s in sections)
        ):
            raise SchemaError(f"{where}: sections must be a list of headings")
        aliases = get_object(type_spec, "superseded_section_aliases")
        if "superseded_section_aliases" in type_spec and (
            not LIFECYCLES[lifecycle_name].supersedable
            or aliases is None
            or any(
                name not in (sections or ()) or not isinstance(alias, str) or not alias
                for name, alias in aliases.items()
            )
        ):
            raise SchemaError(f"{where}: invalid superseded_section_aliases")
    _check_retired_types(module, types, source)
    check_migrations(module.get("migrations", []), f"{source}: migrations")
    return module


def _check_retired_types(module: JsonObject, types: JsonObject, source: str) -> None:
    if "retired_types" not in module:
        return
    names = get_list(module, "retired_types")
    if names is None:
        raise SchemaError(f"{source}: retired_types must be a list")
    seen: set[str] = set()
    for index, item in enumerate(names):
        where = f"{source}: retired_types[{index}]"
        if not isinstance(item, str):
            raise SchemaError(f"{where}: retired type must be a string")
        if not item:
            raise SchemaError(f"{where}: retired type must be a non-empty string")
        if not NAME.match(item):
            raise SchemaError(f"{where}: retired type {item!r} must be a lowercase slug")
        if item in seen:
            raise SchemaError(f"{source}: retired type {item!r} is listed more than once")
        if item not in types:
            raise SchemaError(f"{source}: retired type {item!r} is not declared in types")
        seen.add(item)


def load_module(path: Path) -> JsonObject:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise SchemaError(f"cannot read schema module {path}: {exc}") from exc
    except json.JSONDecodeError as exc:
        raise SchemaError(f"malformed JSON in schema module {path}: {exc}") from exc
    return validate_module(data, str(path))


def parse_module(text: str, source: str) -> JsonObject:
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise SchemaError(f"malformed JSON in schema module {source}: {exc}") from exc
    return validate_module(data, source)


def type_defs(module: JsonObject) -> dict[str, TypeDef]:
    namespace = get_string(module, "namespace")
    if namespace is None:
        raise SchemaError("module namespace must be a string")
    module_types = get_object(module, "types")
    if module_types is None:
        raise SchemaError("module types must be an object")
    retired_names = get_list(module, "retired_types") or []
    retired_set = {item for item in retired_names if isinstance(item, str)}
    defs: dict[str, TypeDef] = {}
    for name in module_types:
        spec = get_object(module_types, name)
        if spec is None:
            raise SchemaError(f"{namespace}:{name}: type must be an object")
        record_type = f"{namespace}:{name}"
        spec_fields = get_object(spec, "fields")
        purpose = get_string(spec, "purpose")
        lifecycle_name = get_string(spec, "lifecycle")
        if spec_fields is None or purpose is None or lifecycle_name is None:
            raise SchemaError(f"{record_type}: invalid type definition")
        fields: dict[str, JsonObject] = {}
        for field_name in spec_fields:
            field_form = get_object(spec_fields, field_name)
            if field_form is None:
                raise SchemaError(f"{record_type}.{field_name}: field form must be an object")
            fields[field_name] = field_form
        lifecycle = LIFECYCLES[lifecycle_name]
        if lifecycle.name == "staged":
            fields[DEPENDS_ON] = {"list": {"ref": record_type}, "optional": True}
        defs[record_type] = TypeDef(
            record_type=record_type,
            purpose=purpose,
            lifecycle=lifecycle,
            fields=fields,
            supersede_only=spec.get("supersede_only") is True,
            retired=name in retired_set,
            superseded_section_aliases={
                heading: alias
                for heading, alias in (get_object(spec, "superseded_section_aliases") or {}).items()
                if isinstance(alias, str)
            },
            sections=tuple(
                section
                for section in (get_list(spec, "sections") or ())
                if isinstance(section, str)
            ),
        )
    return defs


def ref_targets(form: JsonObject) -> list[str]:
    value = form["ref"]
    if isinstance(value, list):
        return list(value)  # pyright: ignore[reportReturnType]  # Preserve unvalidated reference items.
    return [value]  # pyright: ignore[reportReturnType]  # Preserve unvalidated reference values.


class SchemaSet:
    """The types a store accepts, built from its snapshots."""

    def __init__(self, modules: dict[str, JsonObject]):
        self.modules = modules
        self.types: dict[str, TypeDef] = {}
        for module in modules.values():
            self.types.update(type_defs(module))

    @property
    def versions(self) -> dict[str, str]:
        versions: dict[str, str] = {}
        for namespace, module in self.modules.items():
            version = get_string(module, "version")
            if version is not None:
                versions[namespace] = version
        return versions

    @classmethod
    def load(cls, store_root: Path | Backend, config: JsonObject) -> SchemaSet:
        backend = open_backend(store_root, config) if isinstance(store_root, Path) else store_root
        schemas = get_object(config, "schemas")
        if schemas is None:
            raise SchemaError("config.json schemas must be an object")
        modules: dict[str, JsonObject] = {}
        for namespace, raw_version in schemas.items():
            version = raw_version if isinstance(raw_version, str) else None
            if version is None:
                raise SchemaError(f"{namespace}: schema version must be a string")
            text = backend.read_snapshot(namespace)
            if text is None:
                raise SchemaError(
                    f"missing schema snapshot for {namespace!r}: run `canon schemas sync`"
                )
            module = parse_module(text, f"schema snapshot {namespace!r}")
            if module["namespace"] != namespace:
                raise SchemaError(f"{namespace}: snapshot namespace is {module['namespace']!r}")
            if module["version"] != version:
                raise SchemaError(
                    f"{namespace}: snapshot is {module['version']}, config.json pins {version}"
                )
            modules[namespace] = module
        return cls(modules)

    def get(self, record_type: str) -> TypeDef:
        try:
            return self.types[record_type]
        except KeyError:
            raise StoreError(f"unknown record type: {record_type!r}") from None

    def is_retired(self, record_type: str) -> bool:
        return self.get(record_type).retired

    def resolve_type(self, type_arg: object) -> str:
        if not isinstance(type_arg, str) or not type_arg:
            raise StoreError(f"unknown record type: {type_arg!r}")
        if "/" in type_arg or "\\" in type_arg or type_arg in {".", ".."}:
            raise StoreError(f"unsafe record type: {type_arg!r}")
        if type_arg in self.types:
            return type_arg
        suffix = ":" + type_arg
        matches = sorted(t for t in self.types if t.endswith(suffix))
        if len(matches) == 1:
            return matches[0]
        if len(matches) > 1:
            raise StoreError(f"ambiguous record type {type_arg!r}: {matches}")
        raise StoreError(f"unknown record type: {type_arg!r}")
