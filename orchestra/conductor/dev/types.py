from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class ServiceStatus:
    name: str
    health: str
    url: str
    port: int | None
    log: str


@dataclass(frozen=True)
class EnvironmentStatus:
    identity: str
    owner: str
    state: str
    worktree: str
    preview_url: str
    seed: str
    services: tuple[ServiceStatus, ...]
    unresolved: tuple[str, ...]
    error: str = ""

    def as_json(self) -> dict[str, object]:
        return {
            "identity": self.identity,
            "owner": self.owner,
            "state": self.state,
            "worktree": self.worktree,
            "preview_url": self.preview_url,
            "seed": self.seed,
            "error": self.error,
            "unresolved": list(self.unresolved),
            "services": [
                {
                    "name": service.name,
                    "health": service.health,
                    "url": service.url,
                    "port": service.port,
                    "log": service.log,
                }
                for service in self.services
            ],
        }


@dataclass(frozen=True)
class LogChunk:
    service: str
    text: str

    def as_json(self) -> dict[str, object]:
        return {"service": self.service, "text": self.text}


@dataclass(frozen=True)
class DoctorReport:
    ok: bool
    checks: tuple[tuple[str, bool, str], ...]

    def as_json(self) -> dict[str, object]:
        return {
            "ok": self.ok,
            "checks": [
                {"name": name, "ok": passed, "detail": detail}
                for name, passed, detail in self.checks
            ],
        }
