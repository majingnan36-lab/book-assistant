"""Model access scoped to one discussion. Retry state is isolated by stage and book."""
import asyncio
import logging
from contextlib import aclosing

import httpx

from backend.observability.diagnostics import exception_location
from backend.reading.model_client import ModelStreamError, stream_completion
from backend.reading.model_retry import ModelRun, UPSTREAM_ERRORS
from backend.reading.roundtable import RoundtableUnavailable


QA_LOG = logging.getLogger("book_assistant.qa")
ROUNDTABLE_MODEL_ERRORS = UPSTREAM_ERRORS + (ValueError, AttributeError, IndexError)


async def _completion(stream):
    reply = None
    async with aclosing(stream) as events:
        async for kind, output in events:
            if kind == "complete":
                reply = output
    if reply is None:
        raise ValueError("incomplete_model_stream")
    return reply


class RoundtableModel:
    def __init__(self, profiles, client, stats, slots):
        self.profiles = profiles
        self.client = client
        self.stats = stats
        self.slots = slots
        self.runs = {}

    @property
    def fallback_models(self):
        return list(dict.fromkeys(run.profile.label for run in self.runs.values() if run.position))

    async def __call__(self, prompt, context, passages, token_budget, *, repair=False):
        key = context["stage"], context.get("book_id")
        if key not in self.runs:
            self.runs[key] = ModelRun(self.profiles)
        run = self.runs[key]

        async def call(profile, attempt):
            async with asyncio.timeout(150 if profile.local else 90):
                reply = await _completion(stream_completion(
                    self.client, profile, prompt, context, passages, attempt=attempt, repair=repair,
                    thinking=False, token_budget=token_budget, stats=self.stats,
                ))
            yield "complete", reply

        try:
            async with self.slots:
                return await _completion(run.stream(call))
        except ROUNDTABLE_MODEL_ERRORS as error:
            code = error.code if isinstance(error, ModelStreamError) else "-"
            status = (error.status if isinstance(error, ModelStreamError) else error.response.status_code
                      if isinstance(error, httpx.HTTPStatusError) else None)
            if isinstance(error, httpx.HTTPStatusError):
                code = error.response.extensions.get("book_error_code", "-")
            QA_LOG.warning("roundtable.model_failure stage=%s code=%s type=%s", context["stage"], code,
                           exception_location(error))
            reason = str(error) if isinstance(error, ModelStreamError) else type(error).__name__
            raise RoundtableUnavailable(reason, status, code) from None
