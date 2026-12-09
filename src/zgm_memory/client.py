"""A small client for the 0G router's OpenAI-compatible chat completions endpoint, standard library only."""

from __future__ import annotations

import json
import random
import socket
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from zgm_memory import __version__

USER_AGENT = f"0gm-memory/{__version__}"
# 429 is retried unless it is the wallet's memory quota, which a retry cannot fix.
RETRY_STATUS = {408, 409, 425, 429, 500, 502, 503, 504, 520, 522, 524}
QUOTA_MARKERS = ("session quota reached", "quota reached")


class RouterError(Exception):
    """A failed call. `status` is the HTTP status, or 0 for a network error or timeout."""

    def __init__(self, message: str, status: int = 0, *, quota: bool = False, maybe_processed: bool = False):
        super().__init__(message)
        self.status = status
        self.quota = quota
        # True when the request may have reached the model before failing (a read timeout). Saves then risk a
        # duplicate memory if resent, so the caller decides.
        self.maybe_processed = maybe_processed


@dataclass
class Reply:
    text: str
    secs: float
    usd: float
    finish_reason: str | None
    usage: dict[str, Any]
    msa: dict[str, Any]
    request_id: str | None
    model: str | None

    @property
    def auto_compact(self) -> dict[str, Any]:
        return self.msa.get("auto_compact") or {}

    @property
    def tool_called(self) -> Any:
        # The server moved this under `auto` in Nov 2026; read both.
        return (self.msa.get("auto") or {}).get("tool_called") or self.msa.get("tool_called")

    @property
    def read_documents(self) -> int:
        return len(self.msa.get("read_document_ids") or [])


Transport = Callable[[urllib.request.Request, float], tuple[int, bytes]]


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Refuse every redirect, so the Bearer key is never re-sent to another URL. A 3xx comes back as an error."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: ANN001, ANN201
        return None


_OPENER = urllib.request.build_opener(_NoRedirect)


def urllib_transport(req: urllib.request.Request, timeout: float) -> tuple[int, bytes]:
    try:
        with _OPENER.open(req, timeout=timeout) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        try:
            body = e.read() or b""
        except OSError:  # the server closed the connection after the status line
            body = b""
        return e.code, body


@dataclass
class RouterClient:
    key: str = field(repr=False)
    base_url: str
    max_retries: int = 4
    transport: Transport = urllib_transport
    sleep: Callable[[float], None] = time.sleep
    # Called with every request body just before it is sent. Tests use it to prove no secret leaves.
    on_send: Callable[[dict[str, Any]], None] | None = None

    def chat(
        self,
        model: str,
        messages: list[dict[str, str]],
        *,
        max_tokens: int,
        timeout: float,
        retry_on_timeout: bool = True,
    ) -> Reply:
        body = {"model": model, "max_tokens": max_tokens, "messages": messages}
        if self.on_send:
            self.on_send(body)
        data = json.dumps(body).encode()
        last: RouterError | None = None
        for attempt in range(self.max_retries + 1):
            req = urllib.request.Request(
                self.base_url + "/chat/completions",
                data=data,
                method="POST",
                headers={
                    "Authorization": "Bearer " + self.key,
                    "Content-Type": "application/json",
                    "User-Agent": USER_AGENT,
                },
            )
            t0 = time.monotonic()
            try:
                status, raw = self.transport(req, timeout)
            except TimeoutError as e:
                last = RouterError(f"timed out after {timeout:.0f}s", 0, maybe_processed=True)
                if not retry_on_timeout:
                    raise last from e
            except urllib.error.URLError as e:
                reason = e.reason
                if isinstance(reason, (TimeoutError, socket.timeout)):
                    last = RouterError(f"timed out after {timeout:.0f}s", 0, maybe_processed=True)
                    if not retry_on_timeout:
                        raise last from e
                else:
                    last = RouterError(f"network error: {reason}", 0)
                    if _unreachable(reason):
                        raise last from e
            except (ConnectionError, OSError) as e:
                last = RouterError(f"network error: {e}", 0)
                if _unreachable(e):
                    raise last from e
            else:
                secs = time.monotonic() - t0
                if 200 <= status < 300:
                    return _parse(raw, secs)
                detail = _error_detail(raw)
                quota = status == 429 and any(m in detail.lower() for m in QUOTA_MARKERS)
                last = RouterError(f"HTTP {status}: {detail}", status, quota=quota)
                if status in (401, 403):
                    last = RouterError(f"HTTP {status}: the key was refused ({detail})", status)
                if quota or status not in RETRY_STATUS:
                    raise last
            if attempt < self.max_retries:
                self.sleep(_backoff(attempt))
        assert last is not None
        raise last


def _unreachable(err: object) -> bool:
    """No network, DNS failure or nothing listening: retrying in a few seconds will not help, so fail at once."""
    return isinstance(err, (socket.gaierror, ConnectionRefusedError))


def _backoff(attempt: int) -> float:
    """2, 4, 8, 16 s ... capped at 60, with jitter, so several agents on one wallet spread out."""
    base = min(60.0, 2.0 * (2**attempt))
    return base * (0.75 + random.random() * 0.5)


def _error_detail(raw: bytes) -> str:
    text = raw.decode("utf-8", "replace").strip()
    try:
        d = json.loads(text)
        err = d.get("error", d)
        if isinstance(err, dict):
            msg = err.get("message") or err.get("code") or json.dumps(err)
            code = err.get("code") or err.get("type")
            text = f"{code}: {msg}" if code and code != msg else str(msg)
        else:
            text = str(err)
    except ValueError:
        pass
    return text[:300] or "(empty body)"


def _parse(raw: bytes, secs: float) -> Reply:
    try:
        d = json.loads(raw)
    except ValueError as e:
        raise RouterError(f"the router returned a body that is not JSON: {raw[:120]!r}") from e
    trace = d.get("x_0g_trace") or {}
    micro = int((trace.get("billing") or {}).get("total_cost_usd_micro") or 0)
    choice = (d.get("choices") or [{}])[0]
    msg = choice.get("message") or {}
    return Reply(
        text=(msg.get("content") or "").strip(),
        secs=secs,
        usd=micro / 1e6,
        finish_reason=choice.get("finish_reason"),
        usage=d.get("usage") or {},
        msa=d.get("msa") or {},
        request_id=trace.get("request_id") or d.get("id"),
        model=d.get("model"),
    )
