from triage.domain.models import Incident
from triage.infrastructure.heuristic import HeuristicTriager


def make_incident(title: str, description: str) -> Incident:
    return Incident(id="inc-1", title=title, description=description)


def test_tags_auth_incident_and_assigns_auth_oncall() -> None:
    result = HeuristicTriager().triage(make_incident("Login fails", "Session expired"))

    assert result.model_dump() == {
        "incident_id": "inc-1",
        "tags": ["auth"],
        "assignee": "oncall-auth",
        "suggested_fix": "Check recent deploys and logs related to: auth",
        "confidence": 0.7,
    }


def test_matches_keywords_regardless_of_case() -> None:
    result = HeuristicTriager().triage(make_incident("LOGIN BROKEN", "Users see an error"))

    assert result.tags == ["auth"]


def test_lists_every_matched_tag_and_assigns_owner_of_first() -> None:
    result = HeuristicTriager().triage(make_incident("Login fails", "SQL deadlock on sessions"))

    assert (result.tags, result.assignee, result.suggested_fix) == (
        ["auth", "database"],
        "oncall-auth",
        "Check recent deploys and logs related to: auth, database",
    )


def test_marks_incident_without_keywords_as_untriaged() -> None:
    result = HeuristicTriager().triage(make_incident("Page is slow", "Users see a blank screen"))

    assert result.model_dump() == {
        "incident_id": "inc-1",
        "tags": ["untriaged"],
        "assignee": None,
        "suggested_fix": "Check recent deploys and logs related to: untriaged",
        "confidence": 0.2,
    }
