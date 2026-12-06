from __future__ import annotations

from orchestra.tools.cli_tool import CliTool
from orchestra.tools.errors import ToolError


class Cargo(CliTool):
    executable = "cargo"

    def has_clippy(self) -> bool:
        try:
            self._execute(["clippy", "--version"], None)
        except ToolError:
            return False
        return True
