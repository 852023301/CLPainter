from fastapi import APIRouter
from .endpoints import instrument_notes, test_api

api_router = APIRouter()

api_router.include_router(test_api.router, prefix="/test_api", tags=["test_api"])
api_router.include_router(instrument_notes.router)
