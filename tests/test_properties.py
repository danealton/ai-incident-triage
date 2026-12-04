"""Property-based тесты ядра через HTTP-шов: инварианты для произвольного входа."""

import pytest
from fastapi.testclient import TestClient
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from triage.main import app
from triage.models import Incident, Severity

client = TestClient(app)

pytestmark = pytest.mark.usefixtures("store")

# Стор общий на все примеры одного теста: инциденты копятся, но каждый пример
# читает только свой id, поэтому изоляция между примерами не нужна.
shared_store = settings(suppress_health_check=[HealthCheck.function_scoped_fixture])

# Любой Unicode, кроме суррогатов: их нельзя закодировать в UTF-8.
encodable_text = st.characters(exclude_categories=["Cs"])

valid_incident = st.fixed_dictionaries(
    {
        "title": st.text(encodable_text, min_size=1, max_size=200),
        "description": st.text(encodable_text, min_size=1),
        "source": st.text(encodable_text),
        "severity": st.sampled_from(Severity),
    }
)


@shared_store
@given(sent=valid_incident)
def test_returns_accepted_incident_unchanged(sent: dict[str, str]) -> None:
    created = client.post("/incidents", json=sent)

    assert created.status_code == 201
    body = created.json()
    assert {field: body[field] for field in sent} == sent
    assert client.get(f"/incidents/{body['id']}").json() == body


@shared_store
@given(sent=valid_incident)
def test_incident_survives_json_roundtrip(sent: dict[str, str]) -> None:
    incident = Incident.model_validate(client.post("/incidents", json=sent).json())

    assert Incident.model_validate_json(incident.model_dump_json()) == incident
