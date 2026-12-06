"""Install a provider through its configured skills CLI profile."""

from __future__ import annotations

import os
import shlex
import shutil
import subprocess
from pathlib import Path

from installer.adapters.base import BaseAdapter
from installer.model import (
    RETIRED_SKILLS,
    Action,
    ApplyResult,
    Plan,
    Provider,
    RemoveResult,
    VerifyResult,
)

NPX_ENV = "ORCHESTRA_NPX"


class SkillsCliAdapter(BaseAdapter):
    """Delegate one host to ``npx skills add -a <profile>``."""

    def __init__(
        self,
        provider: Provider,
        *,
        base: Path,
        scope: str,
        mode: str,
        source_root: Path,
    ) -> None:
        super().__init__(provider, base=base, scope=scope, mode=mode, source_root=source_root)
        if not provider.profile:
            raise ValueError(f"provider {provider.id!r} needs a skills profile to delegate")
        self.profile = provider.profile

    # -- delegation -----------------------------------------------------

    def command(self) -> tuple[str, ...]:
        executable = os.environ.get(NPX_ENV, "npx")
        scope_flags = ("-g",) if self.scope == "global" else ()
        return (
            executable,
            "skills",
            "add",
            str(self.source_root),
            "-a",
            self.profile,
            "-s",
            "*",
            "-y",
            *scope_flags,
        )

    def _environment(self) -> dict[str, str]:
        env = dict(os.environ)
        if self.scope == "global":
            env["HOME"] = str(self.base)
        return env

    def _retired_skill_directories(self) -> tuple[Path, ...]:
        directories = [self.root / "skills"]
        for directory in self._install_dirs():
            if directory not in directories:
                directories.append(directory)
        return tuple(directories)

    def _install_dirs(self) -> tuple[Path, ...]:
        shared = self.base / ".agents" / "skills"
        own = self.root / self.provider.skills_subdir
        return (shared,) if own == shared else (shared, own)

    def _link_installed_skills(self) -> None:
        directories = self._install_dirs()
        missing: list[str] = []
        for skill in sorted((self.source_root / "skills").iterdir()):
            if skill.name in RETIRED_SKILLS or not (skill / "SKILL.md").is_file():
                continue
            found = [
                directory / skill.name
                for directory in directories
                if (directory / skill.name).exists() or (directory / skill.name).is_symlink()
            ]
            if not found:
                missing.append(skill.name)
            for destination in found:
                if destination.is_symlink():
                    destination.unlink()
                else:
                    shutil.rmtree(destination)
                destination.symlink_to(skill)
        if missing:
            checked = ", ".join(str(directory) for directory in directories)
            raise ValueError(
                f"{self.delegate_label()} did not install {', '.join(missing)} under {checked}"
            )

    def _delegate_text(self) -> str:
        return " ".join(["npx", *(shlex.quote(arg) for arg in self.command()[1:])])

    def delegate_label(self) -> str:
        return f"{self._delegate_text()} (profile: {self.profile})"

    def registration_extra(self) -> dict[str, object]:
        return {
            "profile": self.profile,
            "delegate": self._delegate_text(),
        }

    def plan(self, *, uninstall: bool = False) -> Plan:
        if uninstall:
            return super().plan(uninstall=uninstall)
        return Plan(
            provider=self.provider,
            scope=self.scope,
            mode=self.mode,
            root=self.root,
            actions=(
                Action(kind="delegate", destination=self.root),
                Action(kind="register", destination=self.marker),
            ),
            entries=(),
            note=f"delegate {self.delegate_label()}",
        )

    def apply(self, plan: Plan) -> ApplyResult:
        self.base.mkdir(parents=True, exist_ok=True)
        completed = subprocess.run(
            self.command(),
            cwd=self.base,
            env=self._environment(),
            capture_output=True,
            text=True,
            check=False,
        )
        if completed.returncode != 0:
            raise ValueError(
                f"{self.delegate_label()} exited {completed.returncode}: {completed.stderr.strip()}"
            )
        if self.mode == "symlink":
            self._link_installed_skills()
        self.root.mkdir(parents=True, exist_ok=True)
        removed = self._remove_retired_skills()
        self._write_marker(())
        note = f"delegated to {self.delegate_label()}"
        foreign = self._foreign_skill_note()
        if foreign:
            note = f"{note}; {foreign}"
        return ApplyResult(
            provider=self.provider,
            root=self.root,
            removed=removed,
            note=note,
        )

    def verify(self) -> VerifyResult:
        marker = self.read_marker()
        if marker is None:
            return VerifyResult(
                provider=self.provider,
                root=self.root,
                ok=False,
                problems=("registration missing", *self._retired_skill_problems()),
            )
        problems: list[str] = []
        if marker["provider"] != self.provider.id:
            problems.append(
                f"registration names {marker['provider']!r}, expected {self.provider.id!r}"
            )
        if marker["scope"] != self.scope:
            problems.append(f"registration scope is {marker['scope']!r}, expected {self.scope!r}")
        if marker["mode"] != self.mode:
            problems.append(f"registration mode is {marker['mode']!r}, expected {self.mode!r}")
        if marker.get("profile") != self.profile:
            problems.append(
                f"registration profile is {marker.get('profile')!r}, expected {self.profile!r}"
            )
        for entry in self._marker_entries(marker):
            destination = self.root / entry
            if not (destination.exists() or destination.is_symlink()):
                problems.append(f"missing {entry}")
        problems.extend(self._retired_skill_problems())
        return VerifyResult(
            provider=self.provider,
            root=self.root,
            ok=not problems,
            problems=tuple(problems),
        )

    def remove(self) -> RemoveResult:
        marker = self.read_marker()
        result = super().remove()
        if result.skipped or marker is None:
            return result
        return RemoveResult(
            provider=result.provider,
            root=result.root,
            removed=result.removed,
            skipped=result.skipped,
            note=f"profile {self.profile} stays managed by npx skills",
        )
