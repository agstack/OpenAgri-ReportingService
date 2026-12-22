"""The FastAPI application: registration with GateKeeper at start-up, CORS and the API routes."""

import logging
import os
from contextlib import asynccontextmanager

from fastapi import FastAPI
from starlette.middleware.cors import CORSMiddleware
from core.config import settings
from api.api_v1.api import api_router
from init_gatekeeper import register_apis_to_gatekeeper

# The one logging set-up of the service (the modules only take their logger).
logging.basicConfig(level=logging.INFO)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    """At start-up, with GateKeeper: registers the report endpoints there."""
    if settings.REPORTING_USING_GATEKEEPER:
        register_apis_to_gatekeeper()
    yield


app = FastAPI(
    title="Reporting service", openapi_url="/api/v1/openapi.json", lifespan=lifespan
)


# Set all CORS enabled origins
if settings.REPORTING_BACKEND_CORS_ORIGINS:
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.REPORTING_BACKEND_CORS_ORIGINS,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

app.include_router(api_router, prefix="/api/v1")


@app.get("/version", include_in_schema=False)
def version():
    """The commit this image was built from (OPENAGRI_COMMIT, set at build time), for the GateKeeper's version
    check. Not in the API documentation and not registered with the GateKeeper (it is asked at the internal
    address)."""
    return {"service": "reporting", "commit": os.environ.get("OPENAGRI_COMMIT", "").strip()}
