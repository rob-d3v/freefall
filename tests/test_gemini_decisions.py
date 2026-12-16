import json
from unittest import IsolatedAsyncioTestCase
from unittest.mock import patch

import httpx

from freefall.config import Config
from freefall.decide import get_decider
from freefall.decide.base import Question
from freefall.decide.gemini_decisions import GeminiDecisions
from freefall.providers.base import Frame

FRAME = Frame(b"abc", 2, 1, 0)
QUESTIONS = [
    Question("done", "predicate", "Open?"),
    Question("target", "choice", "Which?", ["a", "b"]),
    Question("risk", "score", "Risk?", levels=3),
]


class GeminiDecisionsTests(IsolatedAsyncioTestCase):
    async def decide(self, handle, questions=QUESTIONS, **kw):
        http = httpx.AsyncClient(transport=httpx.MockTransport(handle))
        with patch("freefall.decide.gemini_decisions.client", return_value=http):
            return await GeminiDecisions(api_key="k").decide(questions, **kw)

    async def test_batch(self):
        calls = []

        def handle(request):
            calls.append(request)
            return httpx.Response(200, json={"answers": {
                "done": {"type": "noul", "noul": 0.3, "confidence": 0.7},
                "target": {"type": "choice", "choice": "a", "probabilities": {"a": 0.8, "b": 0.2}, "confidence": 0.8},
                "risk": {"type": "score", "score": 1.25, "legend": {"0": "x"}, "probabilities": {"0": 0.1, "1": 0.55, "2": 0.35}},
            }, "usage": {"total_output_tokens": 0}})

        result = await self.decide(handle, text="hi", state={"a": 1}, images=[FRAME])
        (request,) = calls
        self.assertEqual(str(request.url), "https://generativelanguage.googleapis.com/v1beta/decisions")
        self.assertEqual(request.headers["x-goog-api-key"], "k")
        body = json.loads(request.content)
        self.assertEqual(body["model"], "gemini-decision-1")
        self.assertEqual(body["input"][0]["type"], "image")
        self.assertEqual(body["input"][0]["data"], "YWJj")
        self.assertEqual(body["input"][1], {"type": "text", "text": "hi\n"})
        self.assertIn('{"a": 1}', body["input"][2]["text"])
        self.assertEqual(body["questions"]["done"], {"type": "noul", "instructions": "Open?"})
        self.assertEqual(body["questions"]["target"]["criteria"], {"a": "", "b": ""})
        self.assertEqual(len(body["questions"]["risk"]["criteria"]), 3)
        self.assertEqual(result[0].probability, 0.3)
        self.assertEqual(result[1].choice, "a")
        self.assertEqual(result[1].probabilities, {"a": 0.8, "b": 0.2})
        self.assertEqual(result[2].score, 1.25)

    async def test_missing_or_wrong_type_fails(self):
        for answers in ({}, {"done": {"type": "choice", "choice": "x"}}, {"done": {"type": "noul", "noul": 2}}):
            with self.assertRaises(ValueError):
                await self.decide(lambda r, a=answers: httpx.Response(200, json={"answers": a}), QUESTIONS[:1])

    async def test_http_error(self):
        with self.assertRaises(httpx.HTTPStatusError):
            await self.decide(lambda r: httpx.Response(403, json={}), QUESTIONS[:1])

    def test_registry(self):
        self.assertEqual(get_decider("gemini-decisions", Config()).model, "gemini-decision-1")
        self.assertEqual(get_decider("gemini-decisions:gemini-decision-2", Config()).model, "gemini-decision-2")
        with self.assertRaises(ValueError):
            get_decider("gemini-decisions:gemini-4-hydrogen", Config())
