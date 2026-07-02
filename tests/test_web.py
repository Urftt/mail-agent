from pathlib import Path

import pytest

from mail_agent.config import Config
from mail_agent.memory import Memory
from mail_agent.models import Category, Classification
from mail_agent.web import create_app
from tests.conftest import make_msg


@pytest.fixture
def client(tmp_path: Path):
    cfg = Config(
        imap_host="localhost",
        imap_port=1143,
        imap_username="x",
        imap_password="x",
        ollama_url="http://localhost:11434",
        ollama_model="test",
        db_path=tmp_path / "test.db",
        ntfy_url="",
        ntfy_topic="",
        ntfy_token="",
    )
    app = create_app(cfg)
    app.config["TESTING"] = True
    return app.test_client(), Memory(cfg.db_path)


def test_dashboard_renders_empty(client):
    http, _ = client
    resp = http.get("/")
    assert resp.status_code == 200
    assert b"Review queue" in resp.data


def test_dashboard_shows_queue_and_decisions(client):
    http, memory = client
    msg = make_msg(sender="shop@x.com", subject="SALE & <deals>")
    memory.enqueue("unsubscribe", msg, {"url": "https://x.com/u"})
    memory.log_decision(msg, Classification(Category.MARKETING, False, 0.9, "promo"), ["label"])
    resp = http.get("/")
    assert b"shop@x.com" in resp.data
    assert b"SALE &amp; &lt;deals&gt;" in resp.data  # escaped, not injected


def test_teach_correction_roundtrip(client):
    http, memory = client
    resp = http.post("/correct", data={"sender": "Shop@X.com", "category": "junk"})
    assert resp.status_code == 302
    assert memory.correction_for("shop@x.com") is Category.JUNK


def test_reject_resolves_and_teaches_backoff(client):
    http, memory = client
    action_id = memory.enqueue("delete", make_msg(sender="shop@x.com"))
    resp = http.post(f"/queue/{action_id}/reject")
    assert resp.status_code == 302
    assert memory.get_action(action_id).status == "rejected"
    assert memory.sender_stats("shop@x.com").rejected_actions == 1


def test_sender_bulk_reject(client):
    http, memory = client
    memory.enqueue("unsubscribe", make_msg(message_id="<1@x>", sender="shop@x.com"))
    memory.enqueue("unsubscribe", make_msg(message_id="<2@x>", sender="shop@x.com", uid=43))
    http.post("/queue/sender", data={"sender": "shop@x.com", "verb": "reject"})
    assert memory.pending_actions() == []
