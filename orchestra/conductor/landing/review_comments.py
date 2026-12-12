"""Read and select external pull request comments."""

from __future__ import annotations

import hashlib
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Literal, Protocol

from orchestra.conductor.landing.github_pr import GitHubClient
from orchestra.tools.cli_tool import JsonValue
from orchestra.tools.github import GitHubError

CommentKind = Literal["line", "conversation", "review"]

REPLY_MARKER = "<!-- orchestra:reply"
_POSTED_REPLY = re.compile(r"<!-- orchestra:reply finding=(comment:[0-9]+:[0-9a-f]{64}) -->")


@dataclass(frozen=True)
class ReviewComment:
    id: int
    kind: CommentKind
    login: str | None
    body: str
    url: str
    in_reply_to_id: int | None = None

    @property
    def fingerprint(self) -> str:
        digest = hashlib.sha256(self.body.encode("utf-8")).hexdigest()
        return f"comment:{self.id}:{digest}"

    @property
    def thread_key(self) -> tuple[CommentKind, int]:
        root = self.in_reply_to_id if self.in_reply_to_id is not None else self.id
        return self.kind, root

    @property
    def is_reply(self) -> bool:
        return self.body.startswith(REPLY_MARKER)


class ReviewCommentClient(GitHubClient, Protocol):
    def account_login(self) -> str: ...

    def pull_request_state(self, number: int) -> tuple[str, str]: ...

    def list_review_comments(self, number: int) -> tuple[Mapping[str, JsonValue], ...]: ...

    def list_conversation_comments(self, number: int) -> tuple[Mapping[str, JsonValue], ...]: ...

    def list_reviews(self, number: int) -> tuple[Mapping[str, JsonValue], ...]: ...

    def reply_to_review_comment(
        self, number: int, top_level_comment_id: int, body: str
    ) -> None: ...

    def post_conversation_comment(self, number: int, body: str) -> None: ...

    def pull_request_body(self, number: int) -> str: ...

    def update_pull_request_body(self, number: int, body: str) -> None: ...


def _read_comment(row: Mapping[str, JsonValue], kind: CommentKind) -> ReviewComment | None:
    error = GitHubError(f"gh api returned an unexpected {kind} comment")
    body = row.get("body")
    if kind == "review":
        state = row.get("state")
        if not isinstance(state, str):
            raise error
        if state == "PENDING" or (isinstance(body, str) and not body.strip()):
            return None
    number = row.get("id")
    url = row.get("html_url")
    if not isinstance(number, int) or isinstance(number, bool):
        raise error
    if not isinstance(url, str) or not isinstance(body, str) or "user" not in row:
        raise error
    user = row["user"]
    login = None
    if user is not None:
        login = user.get("login") if isinstance(user, dict) else None
        if not isinstance(login, str) or not login:
            raise error
    parent = row.get("in_reply_to_id") if kind == "line" else None
    if parent is not None and (not isinstance(parent, int) or isinstance(parent, bool)):
        raise error
    return ReviewComment(number, kind, login, body, url, parent)


def read_comments(client: ReviewCommentClient, number: int) -> tuple[ReviewComment, ...]:
    sources: tuple[tuple[CommentKind, tuple[Mapping[str, JsonValue], ...]], ...] = (
        ("line", client.list_review_comments(number)),
        ("conversation", client.list_conversation_comments(number)),
        ("review", client.list_reviews(number)),
    )
    return tuple(
        comment
        for kind, rows in sources
        for row in rows
        if (comment := _read_comment(row, kind)) is not None
    )


def select_comments(
    comments: Iterable[ReviewComment],
    reviewers: Iterable[str],
    *,
    handled: Iterable[str] = (),
) -> tuple[ReviewComment, ...]:
    logins = {login.casefold() for login in reviewers}
    fingerprints = set(handled)
    return tuple(
        comment
        for comment in comments
        if comment.login is not None
        and comment.login.casefold() in logins
        and not comment.is_reply
        and comment.fingerprint not in fingerprints
    )


def posted_replies(
    comments: Iterable[ReviewComment], reviewers: Iterable[str], account_login: str
) -> dict[str, str]:
    logins = {login.casefold() for login in reviewers}
    logins.add(account_login.casefold())
    replies: dict[str, str] = {}
    for comment in comments:
        if (
            comment.kind == "review"
            or comment.login is None
            or comment.login.casefold() not in logins
        ):
            continue
        marker = _POSTED_REPLY.fullmatch(comment.body.partition("\n")[0].removesuffix("\r"))
        if marker is not None:
            replies.setdefault(marker[1], comment.body)
    return replies
