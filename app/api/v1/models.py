from __future__ import annotations

from fastapi import APIRouter, Response, status

from app.api.deps import CurrentUser, ModelCatalogServiceDep
from app.api.responses import CONFLICT, NOT_FOUND, UNAUTHORIZED, VALIDATION
from app.schemas.model import (
    ModelCreate,
    ModelRead,
    ModelUpdate,
    ProviderRead,
    SyncRequest,
    SyncResult,
)

router = APIRouter(prefix="/models", tags=["Models"], responses=UNAUTHORIZED)


@router.get(
    "",
    response_model=list[ModelRead],
    summary="List your models",
    description=(
        "Your model catalog: each model's limits, discovered capabilities and the parameter "
        "rules agents are validated against, and whether its provider is configured here."
    ),
)
async def list_models(user: CurrentUser, service: ModelCatalogServiceDep) -> list[ModelRead]:
    return await service.list_models(user)


@router.post(
    "",
    response_model=ModelRead,
    status_code=status.HTTP_201_CREATED,
    summary="Add a model to your catalog",
    responses={**CONFLICT, **VALIDATION},
)
async def create_model(
    payload: ModelCreate, user: CurrentUser, service: ModelCatalogServiceDep
) -> ModelRead:
    return await service.create(user, payload)


@router.post(
    "/sync",
    response_model=SyncResult,
    summary="Add or refresh models from a provider",
    description=(
        "Lists the provider's models with this server's credentials (for Anthropic, the one "
        "you chose) and adds them to your catalog. Models already there get fresh limits and "
        "capabilities; their parameter rules are kept. OpenAI sync adds chat models only."
    ),
    responses={**CONFLICT, **VALIDATION},
)
async def sync_models(
    payload: SyncRequest, user: CurrentUser, service: ModelCatalogServiceDep
) -> SyncResult:
    return await service.sync(user, payload.provider)


@router.get(
    "/providers",
    response_model=list[ProviderRead],
    summary="Which providers and credentials this server has",
)
async def list_providers(_: CurrentUser, service: ModelCatalogServiceDep) -> list[ProviderRead]:
    return service.list_providers()


@router.patch(
    "/{model_id}",
    response_model=ModelRead,
    summary="Edit one of your models",
    responses={**NOT_FOUND, **VALIDATION},
)
async def update_model(
    model_id: int, payload: ModelUpdate, user: CurrentUser, service: ModelCatalogServiceDep
) -> ModelRead:
    return await service.update(user, model_id, payload)


@router.delete(
    "/{model_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete one of your models",
    description="Refused with 409 while any of your agents uses the model.",
    responses={**NOT_FOUND, **CONFLICT},
)
async def delete_model(
    model_id: int, user: CurrentUser, service: ModelCatalogServiceDep
) -> Response:
    await service.delete(user, model_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
