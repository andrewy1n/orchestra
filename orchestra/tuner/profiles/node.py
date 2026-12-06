from __future__ import annotations

from orchestra.tuner.profiles.contract import Detection, Repository


class NodeDetector:
    markers: tuple[str, ...] = ("package.json",)

    def detect(self, repository: Repository, directories: tuple[str, ...]) -> Detection:
        del repository, directories
        return Detection()
