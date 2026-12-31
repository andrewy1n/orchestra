import pytest
from canon_support import create, make_project

from orchestra.composer.idea import IdeaError, open_idea


@pytest.fixture
def project(tmp_path):
    return make_project(tmp_path / "repo")


def _ideas(project):
    return [r for r in project.records() if r["record_type"] == "composer:idea"]


def test_open_writes_an_open_idea_with_the_title_first_in_the_body(project):
    record = open_idea(project, "Add a Roadmap", body="More detail.")
    assert record["subject"] == "add-a-roadmap"
    assert record["payload"] == {"status": "open"}
    body = record.get("body")
    assert body is not None
    assert body.splitlines()[0] == "# Add a Roadmap"
    assert body.strip().endswith("More detail.")


def test_open_refuses_a_duplicate_subject_and_writes_nothing_more(project):
    open_idea(project, "Same title")
    with pytest.raises(IdeaError):
        open_idea(project, "Same title")
    assert len(_ideas(project)) == 1


def test_open_stores_area_and_source(project):
    create(project, "composer:area", "dash", {"title": "Dashboard"}, "## Scope\n\nx")
    record = open_idea(project, "Placed", area="dash", source="chat")
    assert record["payload"] == {"status": "open", "area": "dash", "source": "chat"}


def test_open_wraps_an_unknown_area_in_idea_error_and_writes_nothing(project):
    with pytest.raises(IdeaError):
        open_idea(project, "Lost", area="ghost")
    assert _ideas(project) == []
