"""What a client needs to know about this API before a session exists."""

from typing import Annotated

from fastapi import APIRouter, Depends
from pydantic import BaseModel

from northwind_api.state import AppState, get_state

router = APIRouter(prefix="/v1", tags=["config"])


class ClientConfigOut(BaseModel):
    # True when replies come from canned scripts, not a model: the frontend says so
    # on every page.
    scripted_demo: bool


@router.get("/config")
async def client_config(state: Annotated[AppState, Depends(get_state)]) -> ClientConfigOut:
    """Unauthenticated: the landing page reads it before starting a session."""
    return ClientConfigOut(scripted_demo=state.settings.agent_scripted_demo)
