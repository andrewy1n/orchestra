from __future__ import annotations

from orchestra.tuner.profiles.contract import Detection, Repository


class PythonDetector:
    markers: tuple[str, ...] = ("pyproject.toml", "setup.py", "setup.cfg", "requirements.txt")

    def detect(self, repository: Repository, directories: tuple[str, ...]) -> Detection:
        del repository, directories
        return Detection()
