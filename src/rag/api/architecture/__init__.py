"""GET /architecture: how the application works, for the administrators' Architecture page.

Only administrators reach it (rag.api.auth.require_role: /architecture is not in USER_ROUTES), so the text is served
from here rather than built into the web app, whose files anyone can download. It is fixed text about the code, one
module for each section: no setting, address, key or document is read, and nothing here may name one of ours.

Say only what the code does. tests/unit/test_architecture_api.py ties the file names, main numbers, table columns and
roles to the code; the other words have to be updated by hand.
"""

from fastapi import APIRouter, Response

from rag.api.architecture.answering import ANSWERING
from rag.api.architecture.comparison import COMPARISON
from rag.api.architecture.database import DATABASE
from rag.api.architecture.ingestion import INGESTION
from rag.api.architecture.models import ArchitectureResponse, Section
from rag.api.architecture.overview import OVERVIEW
from rag.api.architecture.security import SECURITY

ARCHITECTURE = ArchitectureResponse(
    sections=[
        Section(id="overview", name="Overview"),
        *(Section(id=flow.id, name=flow.name) for flow in (INGESTION, ANSWERING, COMPARISON)),
        Section(id="database", name="Database"),
        Section(id=SECURITY.id, name=SECURITY.name),
    ],
    overview=OVERVIEW,
    flows=[INGESTION, ANSWERING, COMPARISON, SECURITY],
    database=DATABASE,
)


def architecture_routes() -> APIRouter:
    router = APIRouter(tags=["architecture"])

    @router.get("/architecture", response_model=ArchitectureResponse)
    def architecture(response: Response) -> ArchitectureResponse:
        """How the application works: its components, how they connect, and what is built (administrators)."""
        response.headers["Cache-Control"] = "no-store"  # nothing left in the browser for the next person
        return ARCHITECTURE

    return router
