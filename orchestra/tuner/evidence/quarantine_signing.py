from __future__ import annotations

import os
import re
from pathlib import Path

from orchestra.tools.git import Git
from orchestra.tuner.evidence.record_facts import QuarantineFacts
from orchestra.tuner.evidence.signing import sign
from orchestra.tuner.evidence.signing.sign import SignFailure

NAMESPACE = "tuner-quarantine"
SIGNERS_PATH = ".tuner/allowed_signers"
DEFAULT_BRANCH_REFS = ("refs/remotes/origin/HEAD", "refs/remotes/origin/main", "refs/heads/main")
_OPTION = r'[A-Za-z-]+(?:="[^"\\]*")?'
_SIGNER_LINE = re.compile(
    rf'[ \t]*(?P<principals>"[^"]*"|[^ \t"#][^ \t"]*)'
    rf"[ \t]+(?P<options>{_OPTION}(?:,{_OPTION})*)[ \t]+[^ \t].*"
)
_NAMESPACES = re.compile(r'(?:^|,)namespaces="(?P<names>[^"]*)"', re.IGNORECASE)


def _signed_bytes(facts: QuarantineFacts) -> bytes:
    return sign.canonical_bytes(
        {
            "check": facts.check,
            "reason": facts.reason,
            "approver": facts.approver,
            "expires": facts.expires,
            "signed_by": facts.signed_by,
        }
    )


def try_sign_quarantine(facts: QuarantineFacts, key: Path) -> str | SignFailure:
    return sign.try_sign(NAMESPACE, _signed_bytes(facts), key, terminal_passphrase=True)


def default_branch_signers(root: Path) -> bytes:
    git = Git(root, env={**os.environ, "GIT_NO_REPLACE_OBJECTS": "1"})
    for ref in DEFAULT_BRANCH_REFS:
        found = git.run("show-ref", "--verify", "--quiet", ref)
        if found.returncode == 1:
            continue
        commit = git.text("show-ref", "--verify", "--hash", ref)
        return git.show_bytes(commit, SIGNERS_PATH) or b""
    return b""


def _lists(line: str, principal: str) -> bool:
    match = _SIGNER_LINE.fullmatch(line)
    if match is None:
        return False
    namespaces = _NAMESPACES.search(match["options"])
    if namespaces is None or NAMESPACE not in namespaces["names"].split(","):
        return False
    return principal in match["principals"].strip('"').split(",")


def trusted_lines(root: Path, principal: str) -> bytes:
    lines = default_branch_signers(root).decode("utf-8").split("\n")
    return "".join(f"{line}\n" for line in lines if _lists(line, principal)).encode()


def is_signed_by_approver(facts: QuarantineFacts, root: Path) -> bool:
    return sign.verify_principal(
        NAMESPACE,
        _signed_bytes(facts),
        facts.signature,
        trusted_lines(root, facts.approver),
        facts.approver,
    )
