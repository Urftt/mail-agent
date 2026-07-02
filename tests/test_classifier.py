import json

import httpx

from mail_agent.classifier import classify
from mail_agent.llm import OllamaClient
from mail_agent.models import Category
from tests.conftest import make_msg


def fake_llm(response: dict, captured: dict) -> OllamaClient:
    def handler(request: httpx.Request) -> httpx.Response:
        captured["request"] = json.loads(request.content)
        return httpx.Response(200, json={"message": {"content": json.dumps(response)}})

    http = httpx.Client(
        base_url="http://testserver", transport=httpx.MockTransport(handler)
    )
    return OllamaClient("http://testserver", "test-model", http=http)


def test_classify_parses_structured_output():
    captured = {}
    llm = fake_llm(
        {"category": "marketing", "urgent": False, "confidence": 0.87, "reason": "promo blast"},
        captured,
    )
    cls = classify(llm, make_msg(subject="50% OFF everything!"))
    assert cls.category is Category.MARKETING
    assert not cls.urgent
    assert cls.confidence == 0.87
    assert cls.source == "llm"


def test_request_is_schema_constrained_and_deterministic():
    captured = {}
    llm = fake_llm(
        {"category": "junk", "urgent": False, "confidence": 1.0, "reason": "x"}, captured
    )
    classify(llm, make_msg())
    req = captured["request"]
    assert req["format"]["properties"]["category"]["enum"] == [c.value for c in Category]
    assert req["options"]["temperature"] == 0
    assert req["stream"] is False


def test_confidence_is_clamped():
    llm = fake_llm(
        {"category": "junk", "urgent": True, "confidence": 3.5, "reason": "x"}, {}
    )
    assert classify(llm, make_msg()).confidence == 1.0


def test_long_body_is_truncated_in_prompt():
    captured = {}
    llm = fake_llm(
        {"category": "newsletter", "urgent": False, "confidence": 0.9, "reason": "x"}, captured
    )
    classify(llm, make_msg(body_text="x" * 10_000))
    user_msg = captured["request"]["messages"][1]["content"]
    assert len(user_msg) < 2_000
