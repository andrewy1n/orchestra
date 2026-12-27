from __future__ import annotations

from pathlib import Path

import pytest
from canon_support import create, make_project, seed_effort
from conductor_support import Cli, Phase, _land_args, _packet, _review_repo_head, seed

from orchestra.cli import main
from orchestra.tools import Git
from tests.conftest import git, make_git_repo

UNIT = '[verify.unit]\nrunner = ["true", "{tests}", "{report}"]\n'
CHECK = '[checks.a]\nkind = "static"\ncommand = "true"\n'
LEVEL = '[levels.one]\ntrigger = "land"\nbudget = 1\nchecks = ["a"]\n'


def _levels_run(root: Path) -> int:
    return main(["levels", "run", "--trigger", "commit", "--revision", "r", "--cwd", str(root)])


def _check(line: str) -> str:
    return UNIT + CHECK + line


def _level(old: str, new: str) -> str:
    return UNIT + CHECK + LEVEL.replace(old, new)


def test_a_well_formed_config_passes(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    (tmp_path / "orchestra.toml").write_text(UNIT + CHECK + LEVEL, encoding="utf-8")

    assert _levels_run(tmp_path) == 0, capsys.readouterr().err


@pytest.mark.parametrize(
    ("text", "key"),
    [
        ("verify = 5\n", "verify"),
        ("[verify]\nunit = 5\n", "verify.unit"),
        ('[verify.unit]\nrunner = "pytest"\n', "verify.unit.runner"),
        ("[verify.unit]\nrunner = []\n", "verify.unit.runner"),
        ('[verify.unit]\nrunner = ["pytest"]\n', "verify.unit.runner"),
        (UNIT + "[verify]\nother = 5\n", "verify.other"),
        (UNIT + "[verify.other]\nwhen = 2020-01-01\n", "verify.other.when"),
        (UNIT + "[verify]\nreplay = 5\n", "verify.replay"),
        (UNIT + "[verify.replay]\ntechnique = 5\n", "verify.replay.technique"),
        ("land = 5\n" + UNIT, "land"),
        (UNIT + "[land]\nadapter = 5\n", "land.adapter"),
        (UNIT + '[land]\nmerge = "unexpected"\n', "land.merge"),
        (UNIT + '[land]\nui = "unexpected"\n', "land.ui"),
        (UNIT + "[land]\nconfig = 5\n", "land.config"),
        (UNIT + "[land.config]\nwhen = 2020-01-01\n", "land.config.when"),
        ("merge_evidence = 5\n" + UNIT, "merge_evidence"),
        (UNIT + "[merge_evidence]\nadapter = 5\n", "merge_evidence.adapter"),
        (UNIT + '[merge_evidence]\nadapter = "x"\nconfig = 5\n', "merge_evidence.config"),
        ("execute = 5\n" + UNIT, "execute"),
        (UNIT + "[execute]\nsmall_wave_budget_minutes = -1\n", "execute.small_wave_budget_minutes"),
        (UNIT + '[execute]\nlone_task_inline_minutes = "9"\n', "execute.lone_task_inline_minutes"),
        ("checks = 5\n" + UNIT, "checks"),
        ("[checks]\na = 5\n" + UNIT, "checks.a"),
        (UNIT + '[checks.a]\nkind = "other"\ncommand = "true"\n', "checks.a.kind"),
        (UNIT + '[checks.a]\nkind = "static"\ncommand = 5\n', "checks.a.command"),
        (UNIT + '[checks.a]\nkind = "static"\nplugin = 5\n', "checks.a.plugin"),
        (UNIT + '[checks.a]\nkind = "static"\nplugin = "absent"\n', "checks.a.plugin"),
        (_check("cwd = 5\n"), "checks.a.cwd"),
        (_check("timeout = 0\n"), "checks.a.timeout"),
        (_check('gate = "maybe"\n'), "checks.a.gate"),
        (_check('scope = "*.py"\n'), "checks.a.scope"),
        (_check('scope = [""]\n'), "checks.a.scope"),
        (_check('deterministic = "yes"\n'), "checks.a.deterministic"),
        ("levels = 5\n" + UNIT, "levels"),
        ("[levels]\none = 5\n" + UNIT, "levels.one"),
        (_level('"land"', '"never"'), "levels.one.trigger"),
        (_level("budget = 1", "budget = true"), "levels.one.budget"),
        (_level('["a"]', '"a"'), "levels.one.checks"),
        (_level('["a"]', '["absent"]'), "levels.one.checks"),
        (UNIT + CHECK + LEVEL + 'gate = "maybe"\n', "levels.one.gate"),
        ("ci = 5\n" + UNIT, "ci"),
        (UNIT + "[ci]\nworkflow = 5\n", "ci.workflow"),
        (UNIT + '[ci]\npython = ""\n', "ci.python"),
        (UNIT + "[ci]\nonly = 5\n", "ci.only"),
        (UNIT + "[ci]\nonly = [5]\n", "ci.only[0]"),
        (UNIT + '[[ci.only]]\nrun = 5\nreason = "r"\n', "ci.only[0].run"),
        (UNIT + '[[ci.only]]\nrun = "r"\nreason = ""\n', "ci.only[0].reason"),
    ],
)
def test_a_malformed_value_fails_the_command_and_names_the_key(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], text: str, key: str
) -> None:
    (tmp_path / "orchestra.toml").write_text(text, encoding="utf-8")

    code = _levels_run(tmp_path)

    assert code != 0
    assert f"{key} " in capsys.readouterr().err


@pytest.mark.parametrize(
    ("policy", "key"),
    [
        ('[land]\nadapter = "absent"\n', "land.adapter"),
        ('[land]\nadapter = "github-pr"\n[land.config]\nremote = 5\n', "land.config.remote"),
        ('[land]\nadapter = "github-pr"\n[land.config]\nextra = 5\n', "land.config"),
        (
            '[land]\nadapter = "github-pr"\n[land.config]\nrepository = 5\n',
            "land.config.repository",
        ),
        (
            '[land]\nadapter = "github-pr"\n[land.config]\nrepository = "name"\n',
            "land.config.repository",
        ),
    ],
)
def test_land_names_a_malformed_landing_key(
    store: Path, cli: Cli, capsys: pytest.CaptureFixture[str], policy: str, key: str
) -> None:
    phase: Phase = seed(store, cli)
    with (phase.repo / "orchestra.toml").open("a", encoding="utf-8") as config:
        config.write("\n" + policy)
    git(phase.repo, "add", "orchestra.toml")
    git(phase.repo, "commit", "-qm", "land policy")
    _review_repo_head(phase)
    _packet(phase)

    code = main(_land_args(phase))

    assert code == 2
    assert key in capsys.readouterr().err


@pytest.mark.parametrize(
    ("policy", "key"),
    [
        ('[merge_evidence]\nadapter = "absent"\n', "merge_evidence.adapter"),
        (
            '[merge_evidence]\nadapter = "github-actions"\n[merge_evidence.config]\nextra = 5\n',
            "merge_evidence.config",
        ),
    ],
)
def test_merge_evidence_names_a_malformed_evidence_key(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], policy: str, key: str
) -> None:
    project = make_project(tmp_path / "repo")
    seed_effort(project)
    phase = project.resolve("score:phase", "p1")
    project.update(phase["id"], body=f"{phase.get('body') or ''}\n\n## Landing\n")
    root = project.project_root
    with (root / "orchestra.toml").open("a", encoding="utf-8") as config:
        config.write("\n" + policy)
    repo = Git(root)
    repo.run("add", "orchestra.toml")
    repo.run("commit", "-qm", "evidence policy")
    head = repo.head()
    create(
        project,
        "conductor:landing",
        "p1",
        {
            "phase": "p1",
            "effort": "alpha",
            "number": 7,
            "url": "https://github.com/owner/repo/pull/7",
            "head_sha": head,
            "result": "success",
        },
    )
    repo.run("worktree", "add", "-q", "--detach", ".worktrees/p1", head)

    code = main(["merge-evidence", "--phase", "p1", "--cwd", str(root)])

    assert code == 2
    assert key in capsys.readouterr().err


@pytest.mark.parametrize("technique", ["absent", "review"])
def test_verify_verdict_names_a_malformed_replay_technique(
    capsys: pytest.CaptureFixture[str], technique: str
) -> None:
    root = make_git_repo()
    (root / "orchestra.toml").write_text(
        UNIT + f'[verify.replay]\ntechnique = "{technique}"\n', encoding="utf-8"
    )
    tuner = root / ".tuner"
    tuner.mkdir()
    (tuner / "manifest.json").write_text('{"claims": []}', encoding="utf-8")
    (tuner / "allowed_signers").write_text("", encoding="utf-8")
    git(root, "add", "orchestra.toml", ".tuner")
    git(root, "commit", "-qm", "claims")

    code = main(
        ["verify", "verdict", "--cwd", str(root), "--at", "HEAD", "--base", "HEAD", "claim"]
    )

    assert code == 2
    assert "verify.replay.technique" in capsys.readouterr().err
