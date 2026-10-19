"""Panel login tries, for the throttle (ADR 0087)."""

from datetime import UTC, datetime, timedelta

from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import LoginAttempt

WINDOW = timedelta(minutes=15)
# Failures of one username from one IP: a person mistyping, or a guess at one account.
MAX_FAILURES_USER_IP = 5
# Failures from one IP across usernames: a guess at many accounts.
MAX_FAILURES_IP = 30
# Older rows are kept for nothing; pruned on the way.
RETENTION = timedelta(days=1)


def username_key(username: str) -> str:
    return username.strip().casefold()[:64]


class LoginAttemptRepository:
    def __init__(self, session: AsyncSession):
        self._session = session

    async def throttled(self, username: str, ip: str) -> bool:
        """Whether this try is refused before checking the password. A
        success resets the username+IP count; the IP count only expires."""
        key = username_key(username)
        since = datetime.now(UTC) - WINDOW
        last_ok = (
            await self._session.execute(
                select(func.max(LoginAttempt.created_at)).where(
                    LoginAttempt.username_key == key,
                    LoginAttempt.ip == ip,
                    LoginAttempt.succeeded.is_(True),
                )
            )
        ).scalar_one_or_none()
        user_since = max(since, last_ok) if last_ok is not None else since
        user_failures = (
            await self._session.execute(
                select(func.count()).where(
                    LoginAttempt.username_key == key,
                    LoginAttempt.ip == ip,
                    LoginAttempt.succeeded.is_(False),
                    LoginAttempt.created_at > user_since,
                )
            )
        ).scalar_one()
        if user_failures >= MAX_FAILURES_USER_IP:
            return True
        ip_failures = (
            await self._session.execute(
                select(func.count()).where(
                    LoginAttempt.ip == ip,
                    LoginAttempt.succeeded.is_(False),
                    LoginAttempt.created_at > since,
                )
            )
        ).scalar_one()
        return ip_failures >= MAX_FAILURES_IP

    async def record(self, username: str, ip: str, *, succeeded: bool) -> None:
        self._session.add(
            LoginAttempt(username_key=username_key(username), ip=ip[:64], succeeded=succeeded)
        )
        await self._session.execute(
            delete(LoginAttempt).where(LoginAttempt.created_at < datetime.now(UTC) - RETENTION)
        )
        await self._session.flush()
