"""Build, publish and look up the phase visual report."""

from __future__ import annotations

import base64
import html
from io import BytesIO
from pathlib import Path

from PIL import Image

from orchestra.canon.payload_view import payload_field
from orchestra.canon.project import Project
from orchestra.canon.project_config import ProjectConfig, load_project_config
from orchestra.canon.types import Record
from orchestra.conductor.verification.review.visual_evidence import (
    ImagePair,
    VisualEvidence,
    read_visual_evidence,
)
from orchestra.score.planning.artifact_records import ARTIFACT_TYPE, history, publish
from orchestra.tools import Git

_REPORT_SUFFIX = "-visual-report"


def report_subject(phase: str) -> str:
    return f"{phase}{_REPORT_SUFFIX}"


def report_title(phase: str, revision: str) -> str:
    return f"{phase} visual report {revision}"


def has_captured_screens(worktree: Path, config: ProjectConfig) -> bool:
    visual = config.review.visual
    if visual is None:
        return False
    return (worktree / visual.output_dir / "manifest.json").is_file()


def _webp_data(path: Path) -> str:
    with Image.open(path) as image:
        buffer = BytesIO()
        image.save(buffer, format="WEBP")
    encoded = base64.b64encode(buffer.getvalue()).decode("ascii")
    return f"data:image/webp;base64,{encoded}"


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


def build_visual_report(phase: str, revision: str, evidence: VisualEvidence) -> bytes:
    """Return one HTML document with WebP images and a WebM video as data URLs."""
    title = html.escape(report_title(phase, revision))
    parts = [
        '<!doctype html><html><head><meta charset="utf-8">',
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
    if evidence.pairs:
        parts.extend(_pair_html(pair, evidence.before_reason) for pair in evidence.pairs)
    else:
        parts.append("<p>No screens changed.</p>")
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


def visual_report_section(record: Record, dashboard_url: str | None) -> str:
    revision_id = record["id"]
    subject = record["subject"]
    path = f"/#/artifacts/{subject}/{revision_id}"
    href = f"{dashboard_url.rstrip('/')}{path}" if dashboard_url else path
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


def publish_visual_report(
    project: Project,
    worktree: Path,
    phase: str,
    base: str,
    log_dir: Path,
) -> Record | None:
    """Publish `<phase>-visual-report`, or reuse the revision whose title names HEAD."""
    config = load_project_config(worktree)
    if not has_captured_screens(worktree, config):
        return None
    revision = Git(worktree).head()
    existing = find_visual_report(project, phase, revision)
    if existing is not None:
        return existing
    current = project.find(ARTIFACT_TYPE, report_subject(phase))
    evidence = read_visual_evidence(worktree, config, base, log_dir)
    return publish(
        project,
        report_subject(phase),
        Path(f"{report_subject(phase)}.html"),
        build_visual_report(phase, revision, evidence),
        title=report_title(phase, revision),
        phase=phase,
        supersedes=None if current is None else current["id"],
    )


def landing_visual_section(project: Project, worktree: Path, phase: str, head: str) -> str:
    """Return the pull request section, or raise when captured screens have no report."""
    config = load_project_config(worktree)
    visual = config.review.visual
    if visual is None:
        return ""
    report = find_visual_report(project, phase, head)
    if report is not None:
        return visual_report_section(report, visual.dashboard_url)
    if has_captured_screens(worktree, config):
        raise ValueError(f"no visual report for phase {phase!r} at HEAD {head}")
    return ""
