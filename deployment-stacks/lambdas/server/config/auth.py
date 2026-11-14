"""Authentication helpers for API Gateway requests."""

from typing import Any

from fastapi import HTTPException, Request, status


def get_cognito_sub(request: Request) -> str:
    """Return the authenticated Cognito subject from the API Gateway event.

    API Gateway validates the Cognito token before invoking this Lambda. This
    dependency only extracts the resulting claim and rejects direct or
    malformed invocations that do not contain an authenticated subject.
    """
    event: dict[str, Any] = request.scope.get("aws.event", {})
    authorizer: dict[str, Any] = (
        event.get("requestContext", {}).get("authorizer", {})
    )

    # The deployed API is a REST API with a Cognito user-pool authorizer.
    claims = authorizer.get("claims", {})

    # Supporting the HTTP API shape makes local reuse less surprising without
    # changing the REST API's production behavior.
    if not claims:
        claims = authorizer.get("jwt", {}).get("claims", {})

    user_sub = claims.get("sub") if isinstance(claims, dict) else None
    if not isinstance(user_sub, str) or not user_sub:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authenticated user claim is missing",
        )

    return user_sub
