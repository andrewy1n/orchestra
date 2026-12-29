import os
import subprocess
import sys
from pathlib import Path

import pytest

from orchestra.tools.cli_tool import ProcessLock

ROOT = Path(__file__).resolve().parents[2]


def ensure_frontend_bundle(root: Path) -> None:
    frontend = root / "dashboard" / "frontend"
    index = frontend / "dist" / "index.html"
    with ProcessLock.open(frontend) as lock:
        lock.acquire()
        if index.is_file():
            return
        prepared = subprocess.run(
            [sys.executable, "-m", "dashboard.dev", "prepare-build"],
            cwd=root,
            env={**os.environ, "ORCHESTRA_DEV_WORKTREE": str(root)},
            capture_output=True,
            text=True,
            check=False,
            timeout=1800,
        )
    if prepared.returncode != 0 or not index.is_file():
        pytest.fail(
            f"{index} is missing and frontend preparation failed; "
            f"run `npm run build` in dashboard/frontend first\n{prepared.stdout}{prepared.stderr}"
        )


@pytest.fixture(scope="session", autouse=True)
def frontend_bundle_is_built() -> None:
    ensure_frontend_bundle(ROOT)
