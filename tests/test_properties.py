"""Property-based тесты ядра через HTTP-шов: инварианты для произвольного входа."""

import json

import pytest
from fastapi.testclient import TestClient
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from triage.domain.models import Incident, Severity
from triage.main import app

client = TestClient(app)

pytestmark = pytest.mark.usefixtures("service")

# Сервис общий на все примеры одного теста: инциденты копятся, но каждый пример
# читает только свой id, поэтому изоляция между примерами не нужна.
shared_service = settings(suppress_health_check=[HealthCheck.function_scoped_fixture])

# Любой Unicode, кроме суррогатов: их нельзя закодировать в UTF-8.
encodable_text = st.characters(exclude_categories=["Cs"])

valid_incident = st.fixed_dictionaries(
    {
        "title": st.text(encodable_text, min_size=1, max_size=200),
        "description": st.text(encodable_text, min_size=1, max_size=10_000),
        "source": st.text(encodable_text, max_size=100),
        "severity": st.sampled_from(Severity),
    }
)


@shared_service
@given(sent=valid_incident)
def test_returns_accepted_incident_unchanged(sent: dict[str, str]) -> None:
    created = client.post("/incidents", json=sent)

    assert created.status_code == 201
    body = created.json()
    assert {field: body[field] for field in sent} == sent
    assert client.get(f"/incidents/{body['id']}").json() == body


@shared_service
@given(sent=valid_incident)
def test_incident_survives_json_roundtrip(sent: dict[str, str]) -> None:
    incident = Incident.model_validate(client.post("/incidents", json=sent).json())

    assert Incident.model_validate_json(incident.model_dump_json()) == incident


def is_encodable(text: str) -> bool:
    try:
        text.encode()
    except UnicodeEncodeError:
        return False
    return True


# Любой Unicode; суррогаты, управляющие и форматные символы (Cs, Cc, Cf) — с
# заметным весом: в общем потоке их доля около 1%. Длинные строки — повтором
# символа, чтобы не генерировать мегабайт посимвольно; длины у лимитов IncidentIn —
# отдельно: случайная длина до 10^6 в них почти не попадает.
any_char = st.one_of(st.characters(), st.characters(categories=["Cs", "Cc", "Cf"]))
any_length = st.one_of(
    st.integers(0, 10**6),
    st.sampled_from([0, 1, 199, 200, 201, 202, 9_999, 10_000, 10_001]),
)
any_text = st.one_of(
    st.text(any_char, max_size=300),
    st.builds(lambda char, length: char * length, any_char, any_length),
)


@shared_service
@given(title=any_text, description=any_text)
def test_answers_201_413_or_422_never_5xx(title: str, description: str) -> None:
    content = json.dumps({"title": title, "description": description}).encode()
    valid = (
        1 <= len(title) <= 200
        and 1 <= len(description) <= 10_000
        and is_encodable(title)
        and is_encodable(description)
    )
    expected = 413 if len(content) > 128 * 1024 else 201 if valid else 422

    response = client.post(
        "/incidents", content=content, headers={"content-type": "application/json"}
    )

    assert response.status_code == expected
    if expected == 413:  # формат тела 413 — за фреймворком
        return
    body = response.json()
    if expected == 201:
        assert (body["title"], body["description"]) == (title, description)
    elif expected == 422:
        assert isinstance(body["detail"], list)
