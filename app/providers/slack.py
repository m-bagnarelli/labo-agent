"""Slack Web API client for team notifications (ADR 0086).

Single gateway to Slack: nothing else in the app talks to it. A bot token and
`chat.postMessage`, not an Incoming Webhook, because a webhook does not return
the message `ts` and a report's transcript goes in the message's thread.

Slack answers 200 with `{"ok": false, "error": ...}` for most failures, so the
error semantics come from the body as much as from the status code.
"""

from enum import StrEnum

import httpx
import structlog

from app.config import Settings

log = structlog.get_logger(__name__)

_POST_MESSAGE_URL = "https://slack.com/api/chat.postMessage"

# Slack-side trouble worth another attempt; every other error (bad token,
# unknown channel, bot not invited) will fail the same way again.
_RETRYABLE_ERRORS = frozenset(
    {"ratelimited", "internal_error", "fatal_error", "service_unavailable", "request_timeout"}
)


class SlackChannel(StrEnum):
    """Where a notification goes. Each one maps to a channel id in config."""

    REPORTS = "reports"
    ALERTS = "alerts"


class SlackError(RuntimeError):
    """Slack refused or could not be reached. Retryable errors carry
    retryable=True so the outbox worker backs off instead of dead-lettering."""

    def __init__(self, message: str, *, retryable: bool = False):
        super().__init__(message)
        self.retryable = retryable


class SlackNotifier:
    """Posts to the team's Slack channels with one bot token."""

    def __init__(self, settings: Settings, client: httpx.AsyncClient | None = None):
        self._token = settings.slack_bot_token
        self._channels = {
            SlackChannel.REPORTS: settings.slack_reports_channel,
            SlackChannel.ALERTS: settings.slack_alerts_channel,
        }
        self._client = client

    def enabled(self, channel: SlackChannel) -> bool:
        return bool(self._token and self._channels.get(channel))

    async def post(
        self, channel: SlackChannel, text: str, *, blocks: list[dict] | None = None
    ) -> str:
        """Post a top-level message; returns its `ts` (the thread id)."""
        payload: dict = {"text": text}
        if blocks:
            payload["blocks"] = blocks
        return await self._post_message(channel, payload)

    async def reply(self, channel: SlackChannel, thread_ts: str, text: str) -> str:
        """Post a plain-text reply in a message's thread."""
        return await self._post_message(channel, {"text": text, "thread_ts": thread_ts})

    async def _post_message(
        self, channel: SlackChannel, payload: dict, timeout: float = 15.0
    ) -> str:
        if not self.enabled(channel):
            raise SlackError(f"slack channel {channel.value} not configured")
        body = {
            "channel": self._channels[channel],
            "unfurl_links": False,
            "unfurl_media": False,
            **payload,
        }
        headers = {"Authorization": f"Bearer {self._token}"}
        client = self._client or httpx.AsyncClient(timeout=timeout)
        try:
            response = await client.post(
                _POST_MESSAGE_URL, json=body, headers=headers, timeout=timeout
            )
        except httpx.RequestError as exc:  # network trouble: worth retrying
            raise SlackError(f"request failed: {exc}", retryable=True) from exc
        finally:
            if self._client is None:
                await client.aclose()

        if response.status_code >= 500 or response.status_code == 429:
            raise SlackError(f"upstream error {response.status_code}", retryable=True)
        try:
            data = response.json()
        except ValueError as exc:
            raise SlackError(f"unreadable response {response.status_code}") from exc
        if not data.get("ok"):
            error = str(data.get("error") or f"status {response.status_code}")
            raise SlackError(f"slack refused: {error}", retryable=error in _RETRYABLE_ERRORS)
        return str(data.get("ts") or "")
