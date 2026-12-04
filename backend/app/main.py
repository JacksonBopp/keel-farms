from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.api.routes import (
    accounts,
    activations,
    chat,
    data_sources,
    health,
    imports,
    plans,
    policy,
    prospects,
    recommendations,
    reps,
    routes,
)
from app.core.access import is_loopback_request
from app.core.config import settings

app = FastAPI(title="Keel Farms Sales & Delivery Routing Assistant")

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.middleware("http")
async def enforce_local_access(request: Request, call_next):
    if settings.local_only and not is_loopback_request(request):
        return JSONResponse(status_code=403, content={"detail": "This installation is available on the office computer only."})
    return await call_next(request)

app.include_router(health.router, prefix="/api")
app.include_router(recommendations.router, prefix="/api")
app.include_router(routes.router, prefix="/api")
app.include_router(prospects.router, prefix="/api")
app.include_router(reps.router, prefix="/api")
app.include_router(chat.router, prefix="/api")
app.include_router(activations.router, prefix="/api")
app.include_router(data_sources.router, prefix="/api")
app.include_router(accounts.router, prefix="/api")
app.include_router(plans.router, prefix="/api")
app.include_router(imports.router, prefix="/api")
app.include_router(policy.router, prefix="/api")
