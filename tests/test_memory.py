from mail_agent.models import Category, Classification
from tests.conftest import make_msg


def test_correction_roundtrip(memory):
    assert memory.correction_for("a@b.com") is None
    memory.set_correction("A@B.com", Category.WORK)
    assert memory.correction_for("a@b.com") is Category.WORK
    memory.set_correction("a@b.com", Category.JUNK)  # re-correcting overwrites
    assert memory.correction_for("a@b.com") is Category.JUNK


def test_sender_stats_accumulate(memory):
    memory.record_sighting("a@b.com", Category.MARKETING)
    memory.record_sighting("a@b.com", Category.MARKETING)
    memory.record_sighting("a@b.com", Category.JUNK)
    s = memory.sender_stats("a@b.com")
    assert s.seen == 3
    assert s.counts == {"marketing": 2, "junk": 1}


def test_review_feedback_reaches_reputation(memory):
    memory.record_review("a@b.com", approved=False)
    assert memory.sender_stats("a@b.com").rejected_actions == 1
    memory.record_review("a@b.com", approved=True)
    assert memory.sender_stats("a@b.com").approved_actions == 1


def test_queue_lifecycle(memory):
    msg = make_msg()
    action_id = memory.enqueue("delete", msg)
    assert [a.id for a in memory.pending_actions()] == [action_id]
    # queueing the same intent twice does not duplicate
    assert memory.enqueue("delete", msg) == action_id
    memory.resolve_action(action_id, "rejected")
    assert memory.pending_actions() == []
    assert memory.get_action(action_id).status == "rejected"


def test_last_uid_state(memory):
    assert memory.last_uid("INBOX") == 0
    memory.set_last_uid("INBOX", 950)
    assert memory.last_uid("INBOX") == 950


def test_decision_log_and_stats(memory):
    msg = make_msg()
    memory.log_decision(msg, Classification(Category.JUNK, False, 0.9, "spam"), ["label"])
    stats = memory.stats()
    assert stats["decisions_by_category"] == {"junk": 1}
