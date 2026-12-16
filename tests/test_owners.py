from triage.domain.models import Category
from triage.domain.owners import OWNERS


def test_maps_every_category_to_its_oncall_team() -> None:
    assert {category.value: OWNERS[category] for category in Category} == {
        "auth": "oncall-auth",
        "database": "oncall-db",
        "api": "oncall-api",
        "infrastructure": "oncall-infra",
        "other": None,
    }
