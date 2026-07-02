from mail_agent.memory import SenderStats
from mail_agent.models import Category, Classification
from mail_agent.policy import decide
from tests.conftest import make_msg


def stats(**overrides) -> SenderStats:
    defaults = dict(sender="sender@example.com", seen=0, counts={},
                    approved_actions=0, rejected_actions=0)
    defaults.update(overrides)
    return SenderStats(**defaults)


def cls(category: Category, urgent=False, confidence=0.9, source="llm") -> Classification:
    return Classification(category, urgent, confidence, "test", source)


def kinds(actions):
    return [a.kind for a in actions]


def test_junk_gets_labeled_and_delete_queued():
    actions = decide(make_msg(), cls(Category.JUNK), stats())
    assert kinds(actions) == ["label", "queue_delete"]
    assert actions[0].detail["label"] == "ai-junk"


def test_low_confidence_junk_is_not_queued_for_delete():
    actions = decide(make_msg(), cls(Category.JUNK, confidence=0.4), stats())
    assert kinds(actions) == ["label"]


def test_rejected_sender_backs_off_deletes():
    actions = decide(make_msg(), cls(Category.JUNK), stats(rejected_actions=1))
    assert "queue_delete" not in kinds(actions)


def test_correction_overrides_backoff_and_confidence():
    actions = decide(
        make_msg(), cls(Category.JUNK, confidence=0.1, source="correction"), stats(rejected_actions=3)
    )
    assert "queue_delete" in kinds(actions)


def test_marketing_with_one_click_queues_unsubscribe():
    msg = make_msg(
        list_unsubscribe="<https://news.example.com/unsub?u=1>",
        list_unsubscribe_post="List-Unsubscribe=One-Click",
    )
    actions = decide(msg, cls(Category.MARKETING), stats())
    assert "queue_unsubscribe" in kinds(actions)
    unsub = next(a for a in actions if a.kind == "queue_unsubscribe")
    assert unsub.detail["url"] == "https://news.example.com/unsub?u=1"


def test_marketing_without_one_click_is_only_labeled():
    actions = decide(make_msg(list_unsubscribe="<mailto:u@x.com>"), cls(Category.MARKETING), stats())
    assert kinds(actions) == ["label"]


def test_personal_mail_notifies():
    actions = decide(make_msg(), cls(Category.PERSONAL), stats())
    assert kinds(actions) == ["label", "notify"]
    assert actions[1].detail["priority"] == "default"


def test_urgent_anything_notifies_high_priority():
    actions = decide(make_msg(), cls(Category.TRANSACTIONAL, urgent=True), stats())
    notify = next(a for a in actions if a.kind == "notify")
    assert notify.detail["priority"] == "high"


def test_newsletter_is_quiet():
    actions = decide(make_msg(), cls(Category.NEWSLETTER), stats())
    assert kinds(actions) == ["label"]
