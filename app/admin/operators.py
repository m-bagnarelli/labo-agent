"""«Usuarios»: a laboratory's admins manage its operator accounts (ADR 0085).

Behind the configuration admin gate: a tenant-scoped session with
``role = admin``; the break-glass bearer stays out (ADR 0067 §6). Admins
create, rename, reset and deactivate ``role = operator`` rows of their own
laboratory only. Admins (themselves included) are listed but not edited here:
their own account is «Mi perfil». Another laboratory's row is 404.

Temporary passwords are generated here and returned once, in the response
that set them; only their hash is stored. The account must replace one before
the console opens (``must_change_password``). A reset changes the hash, so the
operator's open sessions end with it (ADR 0028 fingerprint).
"""

import re
import secrets
import uuid
from datetime import UTC, datetime

import structlog
from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy.exc import IntegrityError

from app.admin.config import ConfigAdmin
from app.admin.profile import DISPLAY_NAME_MAX_LENGTH
from app.models import Operator
from app.repositories.operators import OperatorRepository

log = structlog.get_logger(__name__)

router = APIRouter(prefix="/admin/config/operators", tags=["admin-config"])

# Logins are typed on phones and read aloud: letters, digits, dot, dash, underscore.
USERNAME_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{2,63}$")
# No 0/O, 1/l/I: the admin reads it to the operator.
_TEMP_ALPHABET = "abcdefghijkmnpqrstuvwxyzABCDEFGHJKLMNPQRSTUVWXYZ23456789"
_TEMP_LENGTH = 12


def temporary_password() -> str:
    return "".join(secrets.choice(_TEMP_ALPHABET) for _ in range(_TEMP_LENGTH))


class OperatorOut(BaseModel):
    id: uuid.UUID
    username: str
    display_name: str
    role: str
    disabled: bool
    must_change_password: bool
    created_at: datetime
    # The caller's own row: edited from «Mi perfil», not here.
    is_me: bool


class OperatorListOut(BaseModel):
    rows: list[OperatorOut]


class OperatorCreateIn(BaseModel):
    username: str = Field(min_length=1, max_length=64)
    display_name: str = Field(min_length=1, max_length=DISPLAY_NAME_MAX_LENGTH)


class OperatorUpdateIn(BaseModel):
    display_name: str | None = Field(default=None, min_length=1, max_length=DISPLAY_NAME_MAX_LENGTH)
    disabled: bool | None = None


class IssuedPasswordOut(BaseModel):
    """Shown once to the admin, never stored in clear."""

    operator: OperatorOut
    temporary_password: str


def _out(row: Operator, principal) -> OperatorOut:
    return OperatorOut(
        id=row.id,
        username=row.username,
        display_name=row.display_name,
        role=row.role,
        disabled=row.disabled_at is not None,
        must_change_password=row.must_change_password,
        created_at=row.created_at,
        is_me=row.id == principal.operator_id,
    )


def _clean_name(name: str) -> str:
    cleaned = name.strip()
    if not cleaned:
        raise HTTPException(status_code=422, detail="display_name_blank")
    return cleaned


async def _editable(session, principal, operator_id: uuid.UUID) -> Operator:
    """A row this admin may change: an operator of their own laboratory."""
    row = await OperatorRepository(session).get_by_id(operator_id)
    if row is None or row.tenant_id != principal.tenant_id:
        raise HTTPException(status_code=404, detail="operator not found")
    if row.role != "operator":
        raise HTTPException(status_code=403, detail="admins_not_editable")
    return row


@router.get("", response_model=OperatorListOut)
async def list_operators(request: Request, principal: ConfigAdmin) -> OperatorListOut:
    async with request.app.state.sessionmaker() as session:
        rows = await OperatorRepository(session).list_for_tenant(principal.tenant_id)
        return OperatorListOut(rows=[_out(row, principal) for row in rows])


@router.post("", response_model=IssuedPasswordOut, status_code=201)
async def create_operator(
    body: OperatorCreateIn, request: Request, principal: ConfigAdmin
) -> IssuedPasswordOut:
    """A new operator with a temporary password. 409 ``username_taken`` when
    the login exists anywhere in the product — without saying where."""
    username = body.username.strip()
    if not USERNAME_PATTERN.match(username):
        raise HTTPException(status_code=422, detail="username_invalid")
    display_name = _clean_name(body.display_name)
    password = temporary_password()
    try:
        async with request.app.state.sessionmaker() as session, session.begin():
            operators = OperatorRepository(session)
            if await operators.get_by_username(username) is not None:
                raise HTTPException(status_code=409, detail="username_taken")
            row = await operators.create(principal.tenant_id, username, display_name, password)
            out = _out(row, principal)
    except IntegrityError as exc:
        # Two admins picked the same login at once: the unique index decides.
        raise HTTPException(status_code=409, detail="username_taken") from exc
    log.info("admin.operator_created", operator_id=str(out.id), by=principal.username)
    return IssuedPasswordOut(operator=out, temporary_password=password)


@router.patch("/{operator_id}", response_model=OperatorOut)
async def update_operator(
    operator_id: uuid.UUID, body: OperatorUpdateIn, request: Request, principal: ConfigAdmin
) -> OperatorOut:
    """Rename, deactivate or reactivate. A deactivated account cannot log in
    and its open sessions end on their next request."""
    async with request.app.state.sessionmaker() as session, session.begin():
        row = await _editable(session, principal, operator_id)
        if body.display_name is not None:
            row.display_name = _clean_name(body.display_name)
        if body.disabled is not None and body.disabled != (row.disabled_at is not None):
            row.disabled_at = datetime.now(UTC) if body.disabled else None
        await session.flush()
        out = _out(row, principal)
    log.info(
        "admin.operator_updated",
        operator_id=str(operator_id),
        disabled=out.disabled,
        by=principal.username,
    )
    return out


@router.post("/{operator_id}/reset-password", response_model=IssuedPasswordOut)
async def reset_password(
    operator_id: uuid.UUID, request: Request, principal: ConfigAdmin
) -> IssuedPasswordOut:
    """A new temporary password; the operator's open sessions end."""
    password = temporary_password()
    async with request.app.state.sessionmaker() as session, session.begin():
        row = await _editable(session, principal, operator_id)
        await OperatorRepository(session).set_password(row, password, temporary=True)
        out = _out(row, principal)
    log.info("admin.operator_password_reset", operator_id=str(operator_id), by=principal.username)
    return IssuedPasswordOut(operator=out, temporary_password=password)
