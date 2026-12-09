"""One canonical reviewer prompt, rendered into each host's frontmatter.

``agents/reviewer.prompt.md`` carries the prompt and the restriction set.
These tests prove the per-host files keep that body byte-for-byte and only
change the frontmatter keys their harness understands (R13). The checkout's
``agents/reviewer.md`` is a generated copy of the Claude rendering, not a
second authored prompt, and a drift check keeps it that way.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

from installer import agents

REPO_ROOT = Path(__file__).resolve().parents[2]
MARKER = ".orchestra-install.json"
GENERATED_AGENT = REPO_ROOT / "agents" / "reviewer.md"


def split_frontmatter(text: str) -> tuple[str, str]:
    assert text.startswith("---\n"), text[:40]
    header, _, body = text[4:].partition("\n---\n")
    assert header, "empty frontmatter"
    return header, body.lstrip("\n")


def run_install(*args: str, source: Path, home: Path) -> subprocess.CompletedProcess:
    env = dict(os.environ)
    env["PYTHONPATH"] = os.pathsep.join([str(REPO_ROOT), env.get("PYTHONPATH", "")]).strip(
        os.pathsep
    )
    env["ORCHESTRA_INSTALL_SOURCE"] = str(source)
    env["HOME"] = str(home)
    return subprocess.run(
        [sys.executable, "-m", "orchestra.cli", "install", *args],
        cwd=str(home.parent),
        env=env,
        capture_output=True,
        text=True,
    )


def test_canonical_prompt_declares_one_restriction_set():
    agent = agents.load(REPO_ROOT)
    assert agent.name == "reviewer"
    assert agent.mode == "subagent"
    assert agent.tools == ("Read", "Grep", "Glob", "Bash")
    assert {"Write", "Edit"} <= set(agent.deny)
    assert agent.store_writes is False
    assert "no store records" in agent.body


def test_claude_rendering_uses_the_canonical_tools_allowlist():
    header, body = split_frontmatter(agents.render("claude", agents.load(REPO_ROOT)))
    assert "name: reviewer" in header
    assert "tools: Read, Grep, Glob, Bash" in header
    assert "Write" not in header
    assert "Edit" not in header
    assert body == agents.load(REPO_ROOT).body


def test_opencode_rendering_is_a_subagent_with_denied_writes():
    header, body = split_frontmatter(agents.render("opencode", agents.load(REPO_ROOT)))
    assert "mode: subagent" in header
    assert "permissions:" in header
    assert '  - action: read\n    resource: "*"\n    effect: allow' in header
    assert '  - action: shell\n    resource: "*"\n    effect: allow' in header
    assert '  - action: edit\n    resource: "*"\n    effect: deny' in header
    assert "action: bash" not in header
    assert "action: write" not in header
    assert "action: apply_patch" not in header
    assert body == agents.load(REPO_ROOT).body


def test_cursor_rendering_is_read_only():
    header, body = split_frontmatter(agents.render("cursor", agents.load(REPO_ROOT)))
    assert "readonly: true" in header
    assert body == agents.load(REPO_ROOT).body


def test_every_host_body_is_the_canonical_body():
    canonical = agents.load(REPO_ROOT)
    rendered = agents.render_all(REPO_ROOT)
    assert set(rendered) == {"claude", "cursor", "opencode"}
    for provider_id, text in rendered.items():
        _, body = split_frontmatter(text)
        assert body == canonical.body, provider_id


def test_checkout_agent_file_is_the_claude_rendering():
    """The tracked ``agents/reviewer.md`` is generated, not authored."""
    assert GENERATED_AGENT.is_file(), f"{GENERATED_AGENT} is missing"
    assert GENERATED_AGENT.read_text(encoding="utf-8") == agents.render(
        "claude", agents.load(REPO_ROOT)
    )


def test_checkout_agent_file_carries_the_canonical_body():
    canonical = agents.load(REPO_ROOT)
    header, body = split_frontmatter(GENERATED_AGENT.read_text(encoding="utf-8"))
    assert body == canonical.body
    assert "name: reviewer" in header
    assert "tools: Read, Grep, Glob, Bash" in header
    assert "mode:" not in header


def run_generator(root: Path, flag: str) -> subprocess.CompletedProcess:
    env = dict(os.environ)
    env["PYTHONPATH"] = os.pathsep.join([str(root), env.get("PYTHONPATH", "")]).strip(os.pathsep)
    return subprocess.run(
        [sys.executable, "-m", "installer.agents", flag],
        cwd=str(root),
        env=env,
        capture_output=True,
        text=True,
    )


def authored_tree(tmp_path: Path) -> Path:
    shutil.copytree(REPO_ROOT / "installer", tmp_path / "installer")
    shutil.copytree(REPO_ROOT / "agents", tmp_path / "agents")
    section = tmp_path / agents.BRIEF_SECTION_PATH
    section.parent.mkdir(parents=True)
    shutil.copy(REPO_ROOT / agents.BRIEF_SECTION_PATH, section)
    return tmp_path


def test_generated_agent_drift_is_detected(tmp_path):
    root = authored_tree(tmp_path)
    built = run_generator(root, "--write")
    assert built.returncode == 0, built.stdout + built.stderr
    clean = run_generator(root, "--check")
    assert clean.returncode == 0, clean.stdout + clean.stderr

    target = root / "agents" / "reviewer.md"
    target.write_text(target.read_text(encoding="utf-8") + "\nhand edit\n")
    drifted = run_generator(root, "--check")
    assert drifted.returncode == 1
    assert "drift" in drifted.stdout.lower()
    assert "reviewer.md" in drifted.stdout


def test_brief_section_drift_is_detected(tmp_path):
    root = authored_tree(tmp_path)
    target = root / agents.BRIEF_SECTION_PATH
    target.write_text(target.read_text(encoding="utf-8") + "\nhand edit\n")
    drifted = run_generator(root, "--check")
    assert drifted.returncode == 1
    assert "reviewer-prompt.md" in drifted.stdout


def test_checkout_generated_files_have_no_drift():
    assert agents.drifted_files(REPO_ROOT) == []
    assert run_generator(REPO_ROOT, "--check").returncode == 0


def test_brief_section_is_the_fallback_preface_and_the_canonical_prompt():
    section = (REPO_ROOT / agents.BRIEF_SECTION_PATH).read_text(encoding="utf-8")
    canonical = (REPO_ROOT / agents.CANONICAL_PATH).read_text(encoding="utf-8")
    assert section == agents.BRIEF_SECTION_PREFACE + canonical
    assert section.startswith("# Reviewer prompt\n\nUse the `reviewer` subagent")


def test_editing_the_canonical_prompt_changes_both_generated_files(tmp_path):
    root = authored_tree(tmp_path)
    canonical = root / "agents" / "reviewer.prompt.md"
    canonical.write_text(
        canonical.read_text(encoding="utf-8").replace(
            "tools: Read, Grep, Glob, Bash", "tools: Read, Grep, Glob"
        ),
        encoding="utf-8",
    )
    stale = run_generator(root, "--check")
    assert stale.returncode == 1
    assert "reviewer.md" in stale.stdout
    assert "reviewer-prompt.md" in stale.stdout
    built = run_generator(root, "--write")
    assert built.returncode == 0, built.stdout + built.stderr
    header, _ = split_frontmatter((root / "agents" / "reviewer.md").read_text(encoding="utf-8"))
    assert "tools: Read, Grep, Glob" in header
    assert "Bash" not in header
    assert run_generator(root, "--check").returncode == 0


def test_generated_agent_is_installed_for_each_native_host(tmp_path):
    home = tmp_path / "home"
    for provider_id in ("claude", "cursor", "opencode"):
        proc = run_install(
            "--only",
            provider_id,
            "--home",
            str(home),
            "--copy",
            source=REPO_ROOT,
            home=home,
        )
        assert proc.returncode == 0, proc.stdout + proc.stderr
        installed = home / f".{provider_id}" / "agents" / "reviewer.md"
        assert installed.is_file(), provider_id
        assert installed.read_text(encoding="utf-8") == agents.render(
            provider_id, agents.load(REPO_ROOT)
        ), provider_id
        assert (home / f".{provider_id}" / MARKER).is_file()


def test_extending_the_canonical_tools_changes_every_host(tmp_path):
    source = tmp_path / "source"
    (source / "agents").mkdir(parents=True)
    (source / "skills" / "init").mkdir(parents=True)
    (source / "skills" / "init" / "SKILL.md").write_text(
        "---\nname: init\ndescription: fixture\n---\n", encoding="utf-8"
    )
    canonical = (REPO_ROOT / "agents" / "reviewer.prompt.md").read_text(encoding="utf-8")
    (source / "agents" / "reviewer.prompt.md").write_text(
        canonical.replace("tools: Read, Grep, Glob, Bash", "tools: Read, Grep, Glob"),
        encoding="utf-8",
    )
    for provider_id in ("claude", "opencode"):
        header, _ = split_frontmatter(agents.render(provider_id, agents.load(source)))
        assert "Bash" not in header, provider_id
        if provider_id == "claude":
            assert "tools: Read, Grep, Glob" in header
            assert "Bash" not in header


def test_missing_canonical_prompt_still_installs_without_an_agent(tmp_path):
    source = tmp_path / "source"
    (source / "skills" / "init").mkdir(parents=True)
    (source / "skills" / "init" / "SKILL.md").write_text(
        "---\nname: init\ndescription: fixture\n---\n", encoding="utf-8"
    )
    home = tmp_path / "home"
    proc = run_install(
        "--only",
        "claude",
        "--home",
        str(home),
        "--copy",
        source=source,
        home=home,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert (home / ".claude" / "skills" / "init" / "SKILL.md").is_file()
    assert not (home / ".claude" / "agents" / "reviewer.md").exists()
    assert "verified: ok" in proc.stdout
