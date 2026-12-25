from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

import pytest

from dashboard.backend.server.pull_requests import PhaseReviewCache, ReviewRead

READ_SECONDS = 8


@dataclass(frozen=True)
class _Review:
    ci_pending: bool


def _watch(review: _Review, seconds: int) -> tuple[list[ReviewRead[_Review]], int]:
    now = 0
    work: list[tuple[int, Callable[[], None]]] = []
    started = 0

    def start(job: Callable[[], None]) -> None:
        nonlocal started
        started += 1
        work.append((now + READ_SECONDS, job))

    cache = PhaseReviewCache[_Review](clock=lambda: float(now), start=start)
    answers: list[ReviewRead[_Review]] = []
    for now in range(seconds):
        if work and work[0][0] <= now:
            work.pop(0)[1]()
        answers.append(cache.current("pr", lambda: review))
    return answers, started


@pytest.mark.parametrize("ci_pending", [True, False])
def test_the_review_stays_available_while_a_slow_read_refreshes_it(ci_pending: bool) -> None:
    review = _Review(ci_pending)
    answers, _ = _watch(review, 300)
    first = answers.index(ReviewRead(review))
    assert set(answers[first:]) == {ReviewRead(review)}


def test_a_review_without_pending_ci_reads_github_less_often() -> None:
    _, pending = _watch(_Review(ci_pending=True), 300)
    _, settled = _watch(_Review(ci_pending=False), 300)
    assert settled * 2 < pending


def test_a_review_with_pending_ci_expires_after_30_seconds_without_an_answer() -> None:
    now = 0.0
    work: list[Callable[[], None]] = []
    cache = PhaseReviewCache[_Review](clock=lambda: now, start=work.append)
    review = _Review(ci_pending=True)
    cache.current("pr", lambda: review)
    work.pop()()
    now = 29.9
    assert cache.current("pr", lambda: review).value == review
    now = 30.0
    assert cache.current("pr", lambda: review).error == "GitHub review data expired"
