from fastapi import APIRouter

from app.api.v1 import agents, auth, executions, health, models, providers, tasks, users

api_router = APIRouter()
api_router.include_router(health.router)
api_router.include_router(auth.router)
api_router.include_router(users.router)
api_router.include_router(agents.router)
api_router.include_router(tasks.router)
api_router.include_router(executions.router)
api_router.include_router(models.router)
api_router.include_router(providers.router)
