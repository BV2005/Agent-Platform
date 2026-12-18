from __future__ import annotations

from fastapi import APIRouter, Response, status

from app.api.deps import CurrentUser, ModelCatalogServiceDep
from app.api.responses import CONFLICT, NOT_FOUND, UNAUTHORIZED, VALIDATION
from app.schemas.model import ModelRead, ModelUpdate

router = APIRouter(prefix="/models", tags=["Models"], responses=UNAUTHORIZED)


@router.get(
    "",
    response_model=list[ModelRead],
    summary="List your models",
    description=(
        "The models your provider connection retrieved (see /providers): their limits and the "
        "parameter rules agents are validated against. Empty until you connect a provider."
    ),
)
async def list_models(user: CurrentUser, service: ModelCatalogServiceDep) -> list[ModelRead]:
    return await service.list_models(user)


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
