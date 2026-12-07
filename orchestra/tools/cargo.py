from __future__ import annotations

import shutil

from orchestra.tools.cli_tool import CliTool


class Cargo(CliTool):
    executable = "cargo"

    def has_clippy(self) -> bool:
        if shutil.which(self.executable) is None:
            return False
        result = self._run(
            [self.executable, "clippy", "--version"],
            cwd=self._cwd,
            input=None,
            timeout=self._timeout,
            capture_output=True,
            text=True,
            check=False,
            env=self._env,
        )
        return result.returncode == 0
