from __future__ import annotations

from orchestra.tuner.profiles.contract import Detection, Repository


class GoDetector:
    markers: tuple[str, ...] = ("go.mod",)

    def detect(self, repository: Repository, directories: tuple[str, ...]) -> Detection:
        del repository, directories
        return Detection()
