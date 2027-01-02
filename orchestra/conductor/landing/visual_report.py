"""Build, publish and look up the phase visual report."""

from __future__ import annotations

import base64
import html
import re
import sys
from contextlib import closing
from io import BytesIO
from pathlib import Path

from PIL import Image

from orchestra.canon.payload_view import payload_field
from orchestra.canon.project import Project
from orchestra.canon.types import Record
from orchestra.conductor.landing.tour_media import TourManifest, read_tour_media
from orchestra.conductor.landing.visual_media import (
    has_visual_media,
    retain_tour_media,
    save_visual_media,
)
from orchestra.conductor.verification.review.review_brief import visual_applies
from orchestra.conductor.verification.review.visual_evidence import (
    ImagePair,
    VisualEvidence,
    VisualEvidenceError,
    has_capture,
    read_visual_evidence,
    reviewed_images,
    visual_digest,
)
from orchestra.config.project_config import load_project_config
from orchestra.score.planning.artifact_records import ARTIFACT_TYPE, export, history, publish
from orchestra.tools import Git

_REPORT_SUFFIX = "-visual-report"


def report_subject(phase: str) -> str:
    return f"{phase}{_REPORT_SUFFIX}"


def report_title(phase: str, revision: str) -> str:
    return f"{phase} visual report {revision}"


def _webp_data(path: Path) -> str:
    with closing(Image.open(path)) as image:
        buffer = BytesIO()
        image.save(buffer, format="WEBP")
    encoded = base64.b64encode(buffer.getvalue()).decode("ascii")
    return f"data:image/webp;base64,{encoded}"


def _screen(pair: ImagePair) -> str:
    return pair.after.name.rpartition("-")[0]


def _equal_html(pair: ImagePair) -> str:
    name = html.escape(pair.after.name)
    source = html.escape(_webp_data(pair.after), quote=True)
    return (
        f"<section><h2>{name}</h2><figure>"
        "<figcaption>Before and after are equal</figcaption>"
        f'<img alt="Before and after {name}" src="{source}"></figure></section>'
    )


def _pair_html(pair: ImagePair, before_reason: str | None) -> str:
    name = html.escape(pair.after.name)
    after = html.escape(_webp_data(pair.after), quote=True)
    if pair.before is None:
        reason = before_reason or "No before image for this screen."
        before = f"<p>{html.escape(reason)}</p>"
    else:
        before_src = html.escape(_webp_data(pair.before), quote=True)
        before = f'<img alt="Before {name}" src="{before_src}">'
    return (
        f"<section><h2>{name}</h2>"
        f"<figure><figcaption>Before</figcaption>{before}</figure>"
        f'<figure><figcaption>After</figcaption><img alt="After {name}" src="{after}"></figure>'
        f"</section>"
    )


def _removed_html(path: Path) -> str:
    name = html.escape(path.name)
    source = html.escape(_webp_data(path), quote=True)
    return (
        f"<section><h2>{name}</h2><figure>"
        "<figcaption>Removed screen. The head capture has no such screen.</figcaption>"
        f'<img alt="Before {name}" src="{source}"></figure></section>'
    )


def _digest_tag(digest: str) -> str:
    return f'<meta name="visual-digest" content="{digest}">'


def _tour_tag(digest: str | None) -> str:
    return "" if digest is None else f'<meta name="tour-digest" content="{html.escape(digest)}">'


def _tour_html(tour: TourManifest) -> str:
    root = tour.root
    if root is None:
        return ""
    parts = ['<section class="tour" data-tour><h1>Tour</h1>']
    for scenario in tour.scenarios:
        parts.append(f'<article data-tour-scenario="{html.escape(scenario.id)}">')
        parts.append(f"<h2>{html.escape(scenario.sentence)}</h2>")
        if scenario.result == "failed":
            detail = scenario.error or "The tour scenario failed."
            parts.append(f"<p>{html.escape(detail)}</p>")
        clip = base64.b64encode((root / scenario.clip).read_bytes()).decode("ascii")
        parts.append(
            f'<video controls src="data:video/webm;base64,{html.escape(clip, quote=True)}"'
            f' aria-label="{html.escape(scenario.sentence, quote=True)}"></video>'
        )
        if scenario.screenshot is not None:
            screenshot = html.escape(_webp_data(root / scenario.screenshot), quote=True)
            parts.append(
                f"<figure><figcaption>Failure</figcaption>"
                f'<img alt="Failure {html.escape(scenario.id)}" src="{screenshot}"></figure>'
            )
        for image in scenario.images:
            name = html.escape(f"{image.name}-{image.width}.png")
            if image.before is None:
                before = "<p>No before image for this image.</p>"
            else:
                source = html.escape(_webp_data(root / image.before), quote=True)
                before = f'<img alt="Before {name}" src="{source}">'
            after = html.escape(_webp_data(root / image.after), quote=True)
            parts.append(
                f"<figure><figcaption>Before</figcaption>{before}</figure>"
                f'<figure><figcaption>After</figcaption><img alt="After {name}" src="{after}">'
                "</figure>"
            )
        parts.append("</article>")
    parts.append("</section>")
    return "".join(parts)


def build_visual_report(
    phase: str, revision: str, evidence: VisualEvidence, tour: TourManifest | None = None
) -> bytes:
    """Return one HTML document with WebP images and WebM clips as data URLs."""
    title = html.escape(report_title(phase, revision))
    parts = [
        '<!doctype html><html><head><meta charset="utf-8">',
        _digest_tag(visual_digest(evidence)),
        _tour_tag(tour.digest if tour is not None else None),
        f"<title>{title}</title>",
        "<style>body{font-family:sans-serif;margin:1rem}img,video{max-width:100%;height:auto}"
        "section{margin:1.5rem 0}figure{display:inline-block;margin:0 1rem 1rem 0}</style>",
        "</head><body>",
        f"<h1>{title}</h1>",
        f"<p>Phase {html.escape(phase)}</p>",
        f"<p>Revision {html.escape(revision)}</p>",
    ]
    if evidence.before_reason:
        parts.append(f"<p>{html.escape(evidence.before_reason)}</p>")
    if tour is not None:
        parts.append(_tour_html(tour))
    sections = {
        pair.after.name: _pair_html(pair, evidence.before_reason) for pair in evidence.pairs
    }
    changed = {_screen(pair) for pair in evidence.pairs}
    rest: list[str] = []
    for pair in evidence.unchanged:
        if _screen(pair) in changed:
            sections[pair.after.name] = _equal_html(pair)
        else:
            rest.append(_equal_html(pair))
    if sections:
        parts.extend(section for _, section in sorted(sections.items()))
    elif not evidence.removed:
        parts.append("<p>No screens changed.</p>")
    if evidence.removed:
        parts.append("<h1>Removed screens</h1>")
        parts.extend(_removed_html(path) for path in evidence.removed)
    if rest:
        parts.append(f"<h1>Unchanged screens</h1>{''.join(rest)}")
    if evidence.video is not None:
        video = base64.b64encode(evidence.video.read_bytes()).decode("ascii")
        parts.append(
            f'<video controls src="data:video/webm;base64,{html.escape(video, quote=True)}"></video>'
        )
    parts.append("</body></html>\n")
    return "".join(parts).encode()


def find_visual_report(project: Project, phase: str, revision: str) -> Record | None:
    """Return the report whose title names `revision`, including a superseded revision."""
    subject = report_subject(phase)
    if project.find(ARTIFACT_TYPE, subject) is None:
        return None
    wanted = report_title(phase, revision)
    for record in history(project, subject):
        title = payload_field(record, "title")
        if title == wanted:
            return record
    return None


def visual_report_section(record: Record, dashboard_url: str) -> str:
    revision_id = record["id"]
    subject = record["subject"]
    href = f"{dashboard_url.rstrip('/')}/#/artifacts/{subject}/{revision_id}"
    return "\n".join(
        [
            "## Visual report",
            "",
            f"[Visual report]({href})",
            "",
            f"Revision: `{revision_id}`",
            "",
            f"`orchestra artifact export --id {revision_id}`",
        ]
    )


def _tour_for_report(log_dir: Path, revision: str, reviewed: str | None) -> TourManifest | None:
    try:
        if reviewed is not None and reviewed != revision:
            retain_tour_media(log_dir, reviewed, revision)
        return read_tour_media(log_dir, revision)
    except (OSError, ValueError) as error:
        print(f"warning: the visual report leaves out the tour: {error}", file=sys.stderr)
        return None


def publish_visual_report(
    project: Project,
    worktree: Path,
    phase: str,
    base: str,
    log_dir: Path,
    *,
    reviewed: str | None,
) -> Record | None:
    """Publish `<phase>-visual-report`, or reuse the revision whose title names HEAD.

    `reviewed` is the revision of the passing review, or None for a Draft. With it, the report
    must hold the images that the review covered. Return None when the capture check does not
    apply, or for a Draft with no capture at HEAD.
    """
    config = load_project_config(worktree)
    visual = config.review.visual
    revision = Git(worktree).head()
    if visual is None or not visual_applies(worktree, config, base=base, phase_head=revision):
        return None
    existing = find_visual_report(project, phase, revision)
    expected: str | None = None
    if reviewed is None:
        if existing is None and not has_capture(worktree, visual.output_dir, revision):
            return None
    else:
        expected = reviewed_images(log_dir, reviewed)
        if expected is None:
            raise VisualEvidenceError(
                f"the review of {phase} at {reviewed[:12]} has no record of its images; "
                f"run `orchestra deliver start {phase}`"
            )
    tour = _tour_for_report(log_dir, revision, reviewed)
    tour_digest = None if tour is None else tour.digest
    content = export(project, existing["id"], by_id=True).decode() if existing is not None else ""
    match = re.search(r'<meta name="visual-digest" content="([a-f0-9]{64})">', content)
    tour_match = re.search(r'<meta name="tour-digest" content="([^"]+)">', content)
    existing_tour = None if tour_match is None else html.unescape(tour_match[1])
    if (
        match is not None
        and expected in (None, match[1])
        and existing_tour == tour_digest
        and has_visual_media(log_dir, revision, match[1])
    ):
        return existing
    evidence = read_visual_evidence(worktree, config, base, log_dir)
    digest = visual_digest(evidence)
    if expected is not None and digest != expected:
        raise VisualEvidenceError(
            f"the captured screens of {phase} differ from the reviewed screens; "
            f"run `orchestra deliver start {phase}`"
        )
    save_visual_media(log_dir, revision, evidence, digest)
    if existing is not None and _digest_tag(digest) in content and existing_tour == tour_digest:
        return existing
    current = project.find(ARTIFACT_TYPE, report_subject(phase))
    return publish(
        project,
        report_subject(phase),
        Path(f"{report_subject(phase)}.html"),
        build_visual_report(phase, revision, evidence, tour=tour),
        title=report_title(phase, revision),
        phase=phase,
        supersedes=None if current is None else current["id"],
    )


def landing_visual_section(worktree: Path, report: Record | None) -> str:
    visual = load_project_config(worktree).review.visual
    if visual is None or report is None:
        return ""
    return visual_report_section(report, visual.dashboard_url)
