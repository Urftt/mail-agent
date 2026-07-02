import pytest

from mail_agent.memory import Memory
from mail_agent.models import EmailMessage


@pytest.fixture
def memory():
    m = Memory(":memory:")
    yield m
    m.close()


def make_msg(**overrides) -> EmailMessage:
    defaults = dict(
        folder="INBOX",
        uid=42,
        message_id="<abc@example.com>",
        sender="sender@example.com",
        sender_name="Sender",
        subject="Hello",
        date="Tue, 01 Jul 2026 10:00:00 +0200",
        body_text="Hi there, just checking in.",
    )
    defaults.update(overrides)
    return EmailMessage(**defaults)
