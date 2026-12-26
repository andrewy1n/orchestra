"""JSON codec for the replica worker pipe.

The worker runs under ``python -I``, so this module uses only the standard library.
"""

from __future__ import annotations

import base64
import json


def pack(message: object) -> bytes:
    return json.dumps(_encode(message), separators=(",", ":"), allow_nan=False).encode()


def unpack(body: bytes) -> object:
    loaded: object = json.loads(body)
    return _decode(loaded)


def _objects(value: object) -> list[object]:
    if not isinstance(value, list | tuple):
        raise ValueError("malformed replica wire sequence")
    items: list[object] = []
    for item in value:  # pyright: ignore[reportUnknownVariableType] -- sequence elements stay object until encoded or decoded
        items.append(item)  # pyright: ignore[reportUnknownArgumentType] -- sequence elements stay object until encoded or decoded
    return items


def _encode(value: object) -> object:
    if isinstance(value, bytes):
        return {"b": base64.b64encode(value).decode("ascii")}
    if isinstance(value, tuple):
        return {"t": [_encode(item) for item in _objects(value)]}  # pyright: ignore[reportUnknownArgumentType] -- tuple elements stay object until encoded
    if isinstance(value, list):
        return [_encode(item) for item in _objects(value)]  # pyright: ignore[reportUnknownArgumentType] -- list elements stay object until encoded
    if value is None or isinstance(value, bool | int | float | str):
        return value
    raise TypeError(f"cannot encode {type(value).__name__} for the replica worker")


def _decode(value: object) -> object:
    if isinstance(value, dict):
        mapping: dict[object, object] = {}
        for key, item in value.items():  # pyright: ignore[reportUnknownVariableType] -- JSON object keys and values are checked below
            mapping[key] = item
        if set(mapping) == {"b"}:
            payload = mapping["b"]
            if not isinstance(payload, str):
                raise ValueError("malformed replica wire bytes")
            return base64.b64decode(payload, validate=True)
        if set(mapping) == {"t"}:
            return tuple(_decode(item) for item in _objects(mapping["t"]))
        raise ValueError("malformed replica wire object")
    if isinstance(value, list):
        return [_decode(item) for item in _objects(value)]  # pyright: ignore[reportUnknownArgumentType] -- list elements stay object until decoded
    if value is None or isinstance(value, bool | int | float | str):
        return value
    raise ValueError("malformed replica wire value")
