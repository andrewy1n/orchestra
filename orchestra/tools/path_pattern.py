from __future__ import annotations

import string

DEFAULT_TEST_PATHS = ("tests/**/*.py",)


def invalid_pattern(value: str) -> str | None:
    if not value:
        return "path must not be empty"
    if value.startswith("/"):
        return "path must be repository-relative"
    if len(value) >= 2 and value[0] in string.ascii_letters and value[1] == ":":
        return "path must not have a drive prefix"
    if "\\" in value:
        return "backslashes are not supported"
    if "\x00" in value:
        return "NUL is not supported"
    for part in value.split("/"):
        if not part:
            return "path must not contain empty segments"
        if part in {".", ".."}:
            return "path must not contain '.' or '..' segments"
        if any(char in part for char in "[]{}"):
            return "brackets and braces are not supported"
        if "**" in part and part != "**":
            return "'**' must occupy a whole path segment"
    return None
