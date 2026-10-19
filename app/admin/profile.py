"""«Mi perfil»: every operator's own account (ADR 0085).

Reads the operator's data, edits the display name, changes the password.
Answers an operator who still has to replace an admin-issued temporary
password (``SessionUser``) — that is how they get out of it. The bearer has
no account here.

A password change re-signs the caller's cookie in the same response: the new
hash changes the fingerprint in the MAC (ADR 0028), which drops every other
session of the account, but not the one that just saved.
"""

from datetime import datetime
from typing import Annotated

import structlog
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field

from app.admin.passwords import verify_password
from app.admin.router import (
    AdminPrincipal,
    _tenant_display_name,
    issue_session,
    require_session,
)
from app.models import Operator, Tenant
from app.repositories.operators import OperatorRepository

log = structlog.get_logger(__name__)

router = APIRouter(prefix="/admin/profile", tags=["admin-profile"])

PASSWORD_MIN_LENGTH = 10
PASSWORD_MAX_LENGTH = 128
DISPLAY_NAME_MAX_LENGTH = 128


async def require_operator(
    principal: Annotated[AdminPrincipal, Depends(require_session)],
) -> AdminPrincipal:
    if principal.operator_id is None:
        raise HTTPException(status_code=403, detail="profile needs an operator session")
    return principal


Me = Annotated[AdminPrincipal, Depends(require_operator)]


class ProfileOut(BaseModel):
    username: str
    display_name: str
    role: str
    tenant_display_name: str
    must_change_password: bool
    created_at: datetime


class ProfileIn(BaseModel):
    display_name: str = Field(min_length=1, max_length=DISPLAY_NAME_MAX_LENGTH)


class PasswordIn(BaseModel):
    current_password: str
    new_password: str = Field(max_length=PASSWORD_MAX_LENGTH)


async def _load(session, principal: AdminPrincipal) -> Operator:
    operator = await OperatorRepository(session).get_by_id(principal.operator_id)
    if operator is None:
        raise HTTPException(status_code=403, detail="invalid admin token")
    return operator


async def _out(request: Request, session, operator: Operator) -> ProfileOut:
    tenant = await session.get(Tenant, operator.tenant_id)
    return ProfileOut(
        username=operator.username,
        display_name=operator.display_name,
        role=operator.role,
        tenant_display_name=_tenant_display_name(request, tenant.slug, tenant.name),
        must_change_password=operator.must_change_password,
        created_at=operator.created_at,
    )


def password_problem(password: str) -> str | None:
    """Why a new password is refused, or None. Shared with admin-issued ones."""
    if len(password) < PASSWORD_MIN_LENGTH:
        return "password_too_short"
    if not password.strip():
        return "password_blank"
    return None


@router.get("", response_model=ProfileOut)
async def get_profile(request: Request, principal: Me) -> ProfileOut:
    async with request.app.state.sessionmaker() as session:
        return await _out(request, session, await _load(session, principal))


@router.patch("", response_model=ProfileOut)
async def update_profile(body: ProfileIn, request: Request, principal: Me) -> ProfileOut:
    name = body.display_name.strip()
    if not name:
        raise HTTPException(status_code=422, detail="display_name_blank")
    async with request.app.state.sessionmaker() as session, session.begin():
        operator = await _load(session, principal)
        operator.display_name = name
        out = await _out(request, session, operator)
    log.info("admin.profile_updated", operator_id=str(principal.operator_id))
    return out


@router.post("/password", response_model=ProfileOut)
async def change_password(
    body: PasswordIn, request: Request, response: Response, principal: Me
) -> ProfileOut:
    """Replace the password; the current one is required, even a temporary one."""
    problem = password_problem(body.new_password)
    if problem is not None:
        raise HTTPException(status_code=422, detail=problem)
    settings = request.app.state.settings
    async with request.app.state.sessionmaker() as session, session.begin():
        operator = await _load(session, principal)
        if not verify_password(body.current_password, operator.password_hash):
            raise HTTPException(status_code=422, detail="current_password_wrong")
        if verify_password(body.new_password, operator.password_hash):
            raise HTTPException(status_code=422, detail="password_unchanged")
        await OperatorRepository(session).set_password(operator, body.new_password, temporary=False)
        issue_session(response, settings, operator)
        out = await _out(request, session, operator)
    log.info("admin.password_changed", operator_id=str(principal.operator_id))
    return out
