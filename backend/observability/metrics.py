"""Counters that can be merged across hours and filtering dimensions."""


def add_call(totals, call, complete):
    totals["requests"] += 1
    totals[call["status"]] += 1
    totals["incomplete"] += not complete
    prompt, output = call["prompt_tokens"], call["completion_tokens"]
    totals["token_samples"] += prompt is not None and output is not None
    for key, value in (("prompt_tokens", prompt), ("completion_tokens", output)):
        if value is not None:
            totals[key] += value
            totals[f"{key}_samples"] += 1
    if call["status"] == "ok":
        for key, value in (("ttft", call["first_text_ms"]), ("duration", call["duration_ms"])):
            if value is not None:
                totals[key] += value
                totals[f"{key}_samples"] += 1


def summarize(totals):
    ok, failed = totals["ok"], totals["error"]
    prompt, output = totals["prompt_tokens"], totals["completion_tokens"]
    result = {
        "requests": totals["requests"], "successes": ok, "failures": failed, "cancelled": totals["cancelled"],
        "success_rate": round(100 * ok / (ok + failed), 2) if ok + failed and not totals["incomplete"] else None,
        "prompt_tokens": prompt if totals["prompt_tokens_samples"] else None,
        "completion_tokens": output if totals["completion_tokens_samples"] else None,
        "tokens": prompt + output if totals["prompt_tokens_samples"] or totals["completion_tokens_samples"] else None,
        "token_samples": totals["token_samples"],
    }
    for key in ("ttft", "duration"):
        count = totals[f"{key}_samples"]
        result[f"{key}_samples"] = count
        result[f"{key}_ms"] = round(totals[key] / count, 2) if count else None
    return result
