"""Google Gemini Decisions API (gemini-decision-1 / gemini-decision-2).

One request per shared observation. Predicates go as `noul` questions,
choices as an option map, scores as an ordered list of levels; the reply's
calibrated probabilities come back as the usual answer rows. No text tokens
are generated (and none are billed).
"""

import json
import os
from time import perf_counter

import httpx

from ..providers._http import client
from .structured import answers, levels, validate

MODELS = ("gemini-decision-1", "gemini-decision-2")
DEFAULT_MODEL = "gemini-decision-1"
_KIND = {"predicate": "noul", "choice": "choice", "score": "score"}


def question(q):
    item = {"type": _KIND[q.kind], "instructions": q.instructions}
    if q.kind == "choice":
        item["criteria"] = {option: "" for option in q.options}
    elif q.kind == "score":
        item["criteria"] = levels(q)
    return item


def content(text, images, state):
    blocks = []
    for frame in images:
        blocks.append({"type": "image", "data": frame.b64(), "mime_type": frame.mime, "resolution": "medium"})
    if text:
        blocks.append({"type": "text", "text": text + "\n"})
    if state is not None:
        blocks.append({"type": "text", "text": "State: " + json.dumps(state) + "\n"})
    return blocks or [{"type": "text", "text": "(no text)"}]


def rows(questions, raw):
    """The Decisions reply as the answer rows `structured.answers` checks."""
    if not isinstance(raw, dict):
        raise ValueError("Decision reply has no answers map")
    out = []
    for q in questions:
        row = raw.get(q.name)
        if not isinstance(row, dict):
            raise ValueError("Incomplete decision answers")
        if row.get("type") != _KIND[q.kind]:
            raise ValueError(f"Refusal or wrong type for {q.name}")
        r = {"name": q.name, "type": q.kind, "confidence": row.get("confidence")}
        if q.kind == "predicate":
            r["probability"] = row.get("noul")
        elif q.kind == "choice":
            r["choice"] = row.get("choice")
            r["probabilities"] = row.get("probabilities")
        else:
            r["score"] = row.get("score")
            r["probabilities"] = row.get("probabilities")
        out.append(r)
    return out


class GeminiDecisions:
    def __init__(self, *, model=DEFAULT_MODEL, api_key=None, base_url="https://generativelanguage.googleapis.com/v1beta"):
        self.model = model
        self.name = f"gemini-decisions:{model}"
        self.api_key = api_key
        self.base_url = base_url.rstrip("/")

    async def decide(self, questions, *, text="", images=(), state=None):
        if not questions:
            return []
        validate(questions)
        start = perf_counter()
        body = {
            "model": self.model,
            "input": content(text, images, state),
            "questions": {q.name: question(q) for q in questions},
        }
        key = self.api_key or os.environ.get("GEMINI_API_KEY") or os.environ["GOOGLE_API_KEY"]
        response = await client(self.base_url).post(
            f"{self.base_url}/decisions",
            json=body,
            headers={"x-goog-api-key": key},
            timeout=httpx.Timeout(30.0, connect=10.0),
        )
        response.raise_for_status()
        return answers(questions, rows(questions, response.json().get("answers")), self.name, start)


def create(model, config):
    model = (model or DEFAULT_MODEL).removeprefix("models/")
    if model not in MODELS:
        raise ValueError(f"Gemini Decisions takes {' or '.join(MODELS)}")
    return GeminiDecisions(
        model=model,
        api_key=config.api_key("gemini"),
        base_url=config.base_url("gemini") or "https://generativelanguage.googleapis.com/v1beta",
    )
