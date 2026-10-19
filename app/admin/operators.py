"""«Usuarios»: a laboratory's admins manage its operator accounts (ADR 0085).

Behind the configuration admin gate: a tenant-scoped session with
``role = admin``; the break-glass bearer stays out (ADR 0067 §6). Admins
create accounts (operator or admin), rename them, issue a new temporary
password, change their role and deactivate them — any account of their own
laboratory except their own, which is «Mi perfil». Another laboratory's row
is 404. A change that touches an admin locks the laboratory's active admins
and re-checks the caller is still one, so two admins demoting each other at
once can never leave the laboratory without an admin.

Temporary passwords are generated here and returned once, in the response
that set them; only their hash is stored. The account must replace one before
the console opens (``must_change_password``). A reset changes the hash, so the
operator's open sessions end with it (ADR 0028 fingerprint).
"""

import re
import secrets
import uuid
from datetime import UTC, datetime
from typing import Literal

import structlog
from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.admin.config import ConfigAdmin
from app.admin.profile import DISPLAY_NAME_MAX_LENGTH
from app.domain.conversation import ConversationState
from app.models import Conversation, Operator
from app.repositories.conversations import ConversationRepository
from app.repositories.operators import OperatorRepository
from app.services.handoff import derive_to_human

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
    # Nothing points at it yet (created by mistake, never used): it can be
    # deleted. Otherwise it can only be deactivated (ADR 0085).
    deletable: bool = False


class OperatorListOut(BaseModel):
    rows: list[OperatorOut]


Role = Literal["operator", "admin"]


class OperatorCreateIn(BaseModel):
    username: str = Field(min_length=1, max_length=64)
    display_name: str = Field(min_length=1, max_length=DISPLAY_NAME_MAX_LENGTH)
    # An admin also edits the laboratory's configuration and manages accounts.
    role: Role = "operator"


class OperatorUpdateIn(BaseModel):
    display_name: str | None = Field(default=None, min_length=1, max_length=DISPLAY_NAME_MAX_LENGTH)
    disabled: bool | None = None
    role: Role | None = None


class IssuedPasswordOut(BaseModel):
    """Shown once to the admin, never stored in clear."""

    operator: OperatorOut
    temporary_password: str


def _out(row: Operator, principal, *, deletable: bool = False) -> OperatorOut:
    return OperatorOut(
        id=row.id,
        username=row.username,
        display_name=row.display_name,
        role=row.role,
        disabled=row.disabled_at is not None,
        must_change_password=row.must_change_password,
        created_at=row.created_at,
        is_me=row.id == principal.operator_id,
        deletable=deletable and row.id != principal.operator_id,
    )


def _clean_name(name: str) -> str:
    cleaned = name.strip()
    if not cleaned:
        raise HTTPException(status_code=422, detail="display_name_blank")
    return cleaned


async def _release_taken(session, operator: Operator) -> int:
    """A deactivated account's taken conversations go to «Necesita persona»
    (ADR 0085): nobody else would answer them while they stay its. The
    patient already talks to a person, so nothing is sent."""
    ids = (
        (
            await session.execute(
                select(Conversation.id).where(
                    Conversation.controlled_by_operator_id == operator.id,
                    Conversation.state == ConversationState.CONTROLADO_POR_HUMANO.value,
                )
            )
        )
        .scalars()
        .all()
    )
    conversations = ConversationRepository(session)
    released = 0
    for conversation_id in ids:
        await conversations.acquire_lock(conversation_id)
        conversation = await session.get(Conversation, conversation_id, populate_existing=True)
        # Re-read under the lock: it may have been given back or taken since.
        if (
            conversation is None
            or conversation.controlled_by_operator_id != operator.id
            or conversation.state != ConversationState.CONTROLADO_POR_HUMANO.value
        ):
            continue
        await derive_to_human(session, conversation, "holder_deactivated", notify=False)
        released += 1
    return released


async def _editable(session, principal, operator_id: uuid.UUID) -> Operator:
    """A row this admin may change: any account of their own laboratory but
    their own. Touching an admin locks the laboratory's active admins and
    re-checks the caller is still one of them (it is the caller's admin role
    that keeps one admin left)."""
    operators = OperatorRepository(session)
    row = await operators.get_by_id(operator_id)
    if row is None or row.tenant_id != principal.tenant_id:
        raise HTTPException(status_code=404, detail="operator not found")
    if row.id == principal.operator_id:
        raise HTTPException(status_code=403, detail="self_not_editable")
    if row.role == "admin":
        admins = await operators.lock_active_admins(principal.tenant_id)
        if principal.operator_id not in {admin.id for admin in admins}:
            raise HTTPException(status_code=403, detail="only an admin edits configuration")
        await session.refresh(row)
    return row


@router.get("", response_model=OperatorListOut)
async def list_operators(request: Request, principal: ConfigAdmin) -> OperatorListOut:
    async with request.app.state.sessionmaker() as session:
        operators = OperatorRepository(session)
        rows = await operators.list_for_tenant(principal.tenant_id)
        used = await operators.with_history([row.id for row in rows])
        return OperatorListOut(
            rows=[_out(row, principal, deletable=row.id not in used) for row in rows]
        )


@router.post("", response_model=IssuedPasswordOut, status_code=201)
async def create_operator(
    body: OperatorCreateIn, request: Request, principal: ConfigAdmin
) -> IssuedPasswordOut:
    """A new account (operator, or admin when asked) with a temporary
    password. 409 ``username_taken`` when the login exists anywhere in the
    product — without saying where."""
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
            row = await operators.create(
                principal.tenant_id, username, display_name, password, role=body.role
            )
            out = _out(row, principal)
    except IntegrityError as exc:
        # Two admins picked the same login at once: the unique index decides.
        raise HTTPException(status_code=409, detail="username_taken") from exc
    log.info(
        "admin.operator_created", operator_id=str(out.id), role=out.role, by=principal.username
    )
    return IssuedPasswordOut(operator=out, temporary_password=password)


@router.patch("/{operator_id}", response_model=OperatorOut)
async def update_operator(
    operator_id: uuid.UUID, body: OperatorUpdateIn, request: Request, principal: ConfigAdmin
) -> OperatorOut:
    """Rename, change the role, deactivate or reactivate. A deactivated
    account cannot log in, its open sessions end on their next request and
    the conversations it had taken go to «Necesita persona»; a role change
    applies on the account's next request."""
    released = 0
    async with request.app.state.sessionmaker() as session, session.begin():
        row = await _editable(session, principal, operator_id)
        if body.display_name is not None:
            row.display_name = _clean_name(body.display_name)
        if body.disabled is not None and body.disabled != (row.disabled_at is not None):
            row.disabled_at = datetime.now(UTC) if body.disabled else None
            if body.disabled:
                released = await _release_taken(session, row)
        if body.role is not None:
            row.role = body.role
        await session.flush()
        out = _out(row, principal)
    log.info(
        "admin.operator_updated",
        operator_id=str(operator_id),
        disabled=out.disabled,
        role=out.role,
        released=released,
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


@router.delete("/{operator_id}", status_code=204)
async def delete_operator(
    operator_id: uuid.UUID, request: Request, principal: ConfigAdmin
) -> Response:
    """Delete an account nothing points at yet — one created by mistake
    (ADR 0085). One with history is 409 ``has_history``: deactivate it
    instead, so what it did keeps its author. The foreign keys back this up
    if something points at it between the check and the delete."""
    try:
        async with request.app.state.sessionmaker() as session, session.begin():
            row = await _editable(session, principal, operator_id)
            operators = OperatorRepository(session)
            if await operators.with_history([row.id]):
                raise HTTPException(status_code=409, detail="has_history")
            username = row.username
            await operators.delete(row)
    except IntegrityError as exc:
        raise HTTPException(status_code=409, detail="has_history") from exc
    log.info("admin.operator_deleted", username=username, by=principal.username)
    return Response(status_code=204)
