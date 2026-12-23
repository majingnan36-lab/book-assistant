import asyncio
import logging
from contextlib import aclosing

import httpx

from backend.observability.diagnostics import diagnostic_model, trace_span
from backend.reading.model_client import ModelContentRejected, ModelStreamError


LOG = logging.getLogger("book_assistant.qa")
RETRY_DELAYS = (0.6, 1.2, 2.4)
UPSTREAM_ERRORS = (httpx.HTTPError, ModelStreamError, TimeoutError)


def retryable(error):
    if isinstance(error, httpx.HTTPStatusError):
        status = error.response.status_code
        return status in {408, 425, 429} or 500 <= status < 600
    return isinstance(error, (httpx.RequestError, ModelStreamError, TimeoutError))


def failure_reason(error):
    if isinstance(error, httpx.HTTPStatusError):
        return f"http_{error.response.status_code}"
    return str(error) if isinstance(error, ModelStreamError) else type(error).__name__


class ModelRun:
    """Retry the current profile, keeping any successful fallback for the rest of the run."""

    def __init__(self, profiles):
        self.profiles = profiles
        self.position = 0
        self.attempts = 0

    @property
    def profile(self):
        return self.profiles[self.position]

    async def stream(self, call):
        while True:
            profile = self.profile
            for retry_index, delay in enumerate((*RETRY_DELAYS, None)):
                self.attempts += 1
                try:
                    async with aclosing(call(profile, self.attempts)) as upstream:
                        async for kind, value in upstream:
                            yield kind, value
                    return
                except ModelContentRejected:
                    raise
                except UPSTREAM_ERRORS as error:
                    reason = failure_reason(error)
                    current = diagnostic_model(profile.model) or "custom"
                    if delay is not None and retryable(error):
                        retry_number = retry_index + 1
                        LOG.warning("model.retry model=%s retry=%s/%s reason=%s", current, retry_number, len(RETRY_DELAYS), reason)
                        yield "model_retry", {"model": profile.label, "retry": retry_number, "total": len(RETRY_DELAYS)}
                        await asyncio.sleep(delay)
                        continue
                    if self.position == len(self.profiles) - 1:
                        raise
                    self.position += 1
                    alternative = diagnostic_model(self.profile.model) or "custom"
                    with trace_span("model.fallback", from_model=current, to_model=alternative, reason=reason):
                        LOG.warning("model.fallback from=%s to=%s reason=%s", current, alternative, reason)
                    yield "model_fallback", {"from_model": profile.label, "model": self.profile.label}
                    break
