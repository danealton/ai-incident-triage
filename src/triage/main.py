"""HTTP-слой: FastAPI-приложение и эндпоинты инцидентов."""

from typing import Annotated

from fastapi import Depends, FastAPI, HTTPException

from triage.config import settings
from triage.models import Incident, IncidentIn
from triage.service import triage
from triage.store import IncidentNotFoundError, IncidentStore, InvalidTransitionError

app = FastAPI(title=settings.app_name, version="0.1.0")
_store = IncidentStore()


def get_store() -> IncidentStore:
    return _store


InjectedStore = Annotated[IncidentStore, Depends(get_store)]


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.post("/incidents", status_code=201)
def create_incident(payload: IncidentIn, store: InjectedStore) -> Incident:
    added = store.add(payload)
    started = store.start_triage(added.id)
    result = triage(started)
    return store.save_triage(result)


@app.get("/incidents")
def list_incidents(store: InjectedStore) -> list[Incident]:
    return store.list()


@app.get("/incidents/{incident_id}")
def get_incident(incident_id: str, store: InjectedStore) -> Incident:
    return _get_or_404(store, incident_id)


@app.post("/incidents/{incident_id}/resolve")
def resolve_incident(incident_id: str, store: InjectedStore) -> Incident:
    try:
        return store.resolve(incident_id)
    except IncidentNotFoundError as error:
        raise HTTPException(status_code=404, detail="incident not found") from error
    except InvalidTransitionError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error


def _get_or_404(store: IncidentStore, incident_id: str) -> Incident:
    incident = store.get(incident_id)
    if incident is None:
        raise HTTPException(status_code=404, detail="incident not found")
    return incident
