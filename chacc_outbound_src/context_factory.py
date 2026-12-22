from typing import Optional

from fastapi import HTTPException
from fastapi.params import Depends
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from .service import OutboundService
from .config import get_outbound_config


_module_context = None

security = HTTPBearer(auto_error=False)

OUTBOUND_MANAGE = "OUTBOUND_MANAGE"
OUTBOUND_PRIVILEGES = [
    (OUTBOUND_MANAGE, "Read and send outbound messages, manage module mappings", "HIGH"),
]


def get_context(context=None):
    global _module_context
    if context:
        _module_context = context
    return _module_context


def set_module_context(context):
    global _module_context
    _module_context = context


def get_module_context():
    return _module_context


async def get_async_db():
    """Get async database session from module context.

    Delegates to the backbone's get_async_db which handles session lifecycle
    (creation, rollback on exception, cleanup).
    """
    context = get_module_context()
    if context is None:
        raise HTTPException(status_code=500, detail="Module not initialized")
    
    gen = context.get_db_async()
    db = await anext(gen)
    try:
        yield db
    finally:
        await gen.aclose()


def get_outbound_service():
    context = get_module_context()
    if context:
        return context.get_service("outbound_service")
    raise RuntimeError("Outbound service not initialized")


async def ensure_outbound_privileges(context) -> None:
    """Register this module's privileges when the authentication module is installed."""
    privilege_service = context.get_service("privilege_service")
    if privilege_service is None:
        return
    try:
        await privilege_service.ensure(OUTBOUND_PRIVILEGES)
    except Exception as exc:
        context.logger.warning(f"chacc_outbound: could not register privileges: {exc}")


async def require_outbound_manage(
    credentials: Optional[HTTPAuthorizationCredentials] = Depends(security),
):
    """FastAPI dependency: the caller must hold ``OUTBOUND_MANAGE``.

    Returns the user, or None when no authentication module is installed.
    """
    context = get_module_context()
    if context is None:
        raise HTTPException(status_code=500, detail="Module not initialized")

    has_privileges = context.get_service("has_privileges")
    if has_privileges:
        return await has_privileges(credentials, [OUTBOUND_MANAGE])

    # Authentication is installed but too old to check privileges: do not open the routes.
    if context.get_service("get_current_user"):
        raise HTTPException(status_code=500, detail="Privilege check unavailable")
    return None
