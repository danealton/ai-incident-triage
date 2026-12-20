from fakes import DEFAULT, result_of

from triage.domain.models import Incident, Severity
from triage.infrastructure.heuristic import HeuristicTriager


def make_incident(
    title: str, description: str, severity: Severity = Severity.MEDIUM
) -> Incident:
    return Incident(id="inc-1", tenant=DEFAULT, title=title, description=description, severity=severity)


def test_triages_auth_incident_keeping_declared_severity() -> None:
    incident = make_incident("Login fails", "Session expired", Severity.CRITICAL)

    result = result_of(HeuristicTriager(), incident)

    assert result.model_dump() == {
        "incident_id": "inc-1",
        "category": "auth",
        "severity": "critical",
        "summary": "Login fails",
        "suggested_actions": ["Check recent deploys and logs related to: auth"],
        "assignee": "oncall-auth",
        "confidence": 0.7,
        "triager": "heuristic",
    }


def test_matches_keywords_regardless_of_case() -> None:
    result = result_of(HeuristicTriager(), make_incident("LOGIN BROKEN", "Users see an error"))

    assert result.category == "auth"


def test_picks_category_of_first_matched_rule_and_lists_every_match() -> None:
    result = result_of(HeuristicTriager(), make_incident("SQL deadlock", "login fails"))

    assert (result.category, result.assignee, result.suggested_actions) == (
        "auth",
        "oncall-auth",
        ["Check recent deploys and logs related to: auth, database"],
    )


def test_orders_matches_by_rule_and_assigns_owner_of_category() -> None:
    result = result_of(HeuristicTriager(), make_incident("HTTP 500 on endpoint", "Postgres deadlock"))

    assert (result.category, result.assignee, result.suggested_actions) == (
        "database",
        "oncall-db",
        ["Check recent deploys and logs related to: database, api"],
    )


def test_puts_incident_without_keywords_into_other_without_owner() -> None:
    result = result_of(HeuristicTriager(), make_incident("Page is slow", "Users see a blank screen"))

    assert result.model_dump() == {
        "incident_id": "inc-1",
        "category": "other",
        "severity": "medium",
        "summary": "Page is slow",
        "suggested_actions": ["Check recent deploys and logs related to: other"],
        "assignee": None,
        "confidence": 0.2,
        "triager": "heuristic",
    }
