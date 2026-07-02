from mail_agent.unsubscribe import one_click_url

POST = "List-Unsubscribe=One-Click"


def test_https_one_click():
    assert (
        one_click_url("<https://x.com/unsub?u=1>", POST) == "https://x.com/unsub?u=1"
    )


def test_requires_post_header():
    assert one_click_url("<https://x.com/unsub>", None) is None
    assert one_click_url("<https://x.com/unsub>", "something-else") is None


def test_mailto_only_is_rejected():
    assert one_click_url("<mailto:unsub@x.com>", POST) is None


def test_picks_https_among_mailto():
    header = "<mailto:unsub@x.com>, <https://x.com/unsub>"
    assert one_click_url(header, POST) == "https://x.com/unsub"


def test_http_not_https_is_rejected():
    assert one_click_url("<http://x.com/unsub>", POST) is None


def test_missing_header():
    assert one_click_url(None, POST) is None
