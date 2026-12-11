from dataclasses import replace
from pathlib import Path

import pytest

from orchestra.conductor.landing.review_comments import (
    ReviewCommentClient,
    posted_replies,
    read_comments,
    select_comments,
)
from orchestra.tools import JsonValue
from orchestra.tools.github import GitHubError, GitHubGh


def _row(number: int, login: str, body: str, **fields: JsonValue) -> dict[str, JsonValue]:
    return {
        "id": number,
        "user": {"login": login},
        "body": body,
        "html_url": f"https://github.com/o/r/pull/7#comment-{number}",
        **fields,
    }


class FakeComments(GitHubGh):
    def list_review_comments(self, number: int) -> tuple[dict[str, JsonValue], ...]:
        assert number == 7
        return (
            _row(1, "outsider", "Other author's root"),
            _row(2, "Reviewer", "Please fix this", in_reply_to_id=1),
            _row(3, "reviewer", "<!-- orchestra:reply finding=ignored -->\nFixed"),
            _row(4, "reviewer", "> <!-- orchestra:reply finding=quoted -->"),
        )

    def list_conversation_comments(self, number: int) -> tuple[dict[str, JsonValue], ...]:
        assert number == 7
        return (_row(1, "reviewer", "Conversation"), _row(5, "outsider", "Ignore me"))

    def list_reviews(self, number: int) -> tuple[dict[str, JsonValue], ...]:
        assert number == 7
        return (
            _row(6, "reviewer", "Still pending", state="PENDING"),
            _row(7, "reviewer", "", state="APPROVED"),
            _row(8, "reviewer", "Review summary", state="CHANGES_REQUESTED"),
        )


def test_intake_filters_sources_and_keeps_thread_roots(tmp_path: Path) -> None:
    client: ReviewCommentClient = FakeComments(tmp_path)

    comments = select_comments(read_comments(client, 7), ["REVIEWER"])

    assert [(comment.kind, comment.id) for comment in comments] == [
        ("line", 2),
        ("line", 4),
        ("conversation", 1),
        ("review", 8),
    ]
    assert [comment.thread_key for comment in comments] == [
        ("line", 1),
        ("line", 4),
        ("conversation", 1),
        ("review", 8),
    ]


def test_handled_fingerprint_skips_only_that_body_version(tmp_path: Path) -> None:
    client = FakeComments(tmp_path)
    original = read_comments(client, 7)[1]
    edited = replace(original, body=original.body + "\n")

    assert original.fingerprint.startswith("comment:2:")
    assert edited.thread_key == original.thread_key
    assert select_comments([original, edited], ["reviewer"], handled=[original.fingerprint]) == (
        edited,
    )


def test_malformed_comment_rows_stop_intake(tmp_path: Path) -> None:
    class Rows(GitHubGh):
        def __init__(
            self, line: tuple[dict[str, JsonValue], ...], review: tuple[dict[str, JsonValue], ...]
        ) -> None:
            super().__init__(tmp_path)
            self.line = line
            self.review = review

        def list_review_comments(self, number: int) -> tuple[dict[str, JsonValue], ...]:
            return self.line

        def list_conversation_comments(self, number: int) -> tuple[dict[str, JsonValue], ...]:
            return ()

        def list_reviews(self, number: int) -> tuple[dict[str, JsonValue], ...]:
            return self.review

    valid = _row(1, "reviewer", "Please fix")
    missing_url = {key: value for key, value in valid.items() if key != "html_url"}
    rejected = (
        ((), (_row(2, "reviewer", "Review", state=1),)),
        (({**valid, "id": True},), ()),
        ((missing_url,), ()),
        (({**valid, "user": "reviewer"},), ()),
        (({**valid, "user": {"login": ""}},), ()),
        (({**valid, "in_reply_to_id": "thread"},), ()),
    )
    for line, review in rejected:
        with pytest.raises(GitHubError, match="unexpected"):
            read_comments(Rows(line, review), 7)
    (anonymous,) = read_comments(Rows(({**valid, "user": None},), ()), 7)
    assert anonymous.login is None


def test_posted_replies_require_a_trusted_author_and_initial_marker(tmp_path: Path) -> None:
    client = FakeComments(tmp_path)
    target = read_comments(client, 7)[1]
    marker = f"<!-- orchestra:reply finding={target.fingerprint} -->"
    reply = replace(target, login="Account", body=f"{marker}\nFixed.")

    assert posted_replies([reply], ["reviewer"], "ACCOUNT") == {target.fingerprint: reply.body}
    assert posted_replies([replace(reply, login="REVIEWER")], ["reviewer"], "account") == {
        target.fingerprint: reply.body
    }
    assert (
        posted_replies(
            [replace(reply, login="outsider"), replace(reply, body=f"> {reply.body}")],
            ["reviewer"],
            "account",
        )
        == {}
    )
