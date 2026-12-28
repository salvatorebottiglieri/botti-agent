"""Notification routes — push subscription registry."""

from __future__ import annotations

from typing import TYPE_CHECKING, Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Response
from fastapi.params import Path

from cortex.api.auth import get_api_key
from cortex.api.dependencies import get_push_subscription_repository
from cortex.api.schemas import PushSubscriptionRequest, PushSubscriptionResponse

if TYPE_CHECKING:
    from cortex.notifications import PushSubscriptionRepository

router = APIRouter(prefix="/notifications", tags=["notifications"])


@router.post(
    "/subscriptions",
    response_model=PushSubscriptionResponse,
    summary="Register a push subscription",
    description=(
        "Upserts one device UnifiedPush endpoint by URL and returns the stored row; "
        "a repeat registration keeps the same id."
    ),
)
async def register_subscription(
    request: PushSubscriptionRequest,
    key: str = Depends(get_api_key),
    repository: PushSubscriptionRepository = Depends(get_push_subscription_repository),
) -> PushSubscriptionResponse:
    """Register or update a push endpoint."""
    subscription = await repository.upsert(request.endpoint, request.device_label)
    return PushSubscriptionResponse(
        id=subscription.id,
        endpoint=subscription.endpoint,
        device_label=subscription.device_label,
        created_at=subscription.created_at,
        updated_at=subscription.updated_at,
    )


@router.delete(
    "/subscriptions/{subscription_id}",
    status_code=204,
    summary="Remove a push subscription",
    description="Idempotent delete: an unknown id is still 204 No Content.",
)
async def remove_subscription(
    subscription_id: Annotated[UUID, Path(description="Subscription ID")],
    key: str = Depends(get_api_key),
    repository: PushSubscriptionRepository = Depends(get_push_subscription_repository),
) -> Response:
    """Remove a push endpoint; the result is always 204."""
    await repository.remove(subscription_id)
    return Response(status_code=204)
