from __future__ import annotations

import unittest
from email.message import EmailMessage

from mail_agent.parser import extract_body, parse_message


class ParserTests(unittest.TestCase):
    def test_parse_message_extracts_identity_and_plain_body(self) -> None:
        message = EmailMessage()
        message["From"] = "Support Person <Support@Example.com>"
        message["To"] = "Owner <owner@example.net>"
        message["Cc"] = "Other <other@example.net>"
        message["Subject"] = "Re: Case 42"
        message["Message-ID"] = "<reply@example.com>"
        message["In-Reply-To"] = "<root@example.com>"
        message.set_content("Hello from support.")

        parsed = parse_message(message.as_bytes(), uid="99")

        self.assertEqual(parsed.uid, "99")
        self.assertEqual(parsed.sender_email, "support@example.com")
        self.assertEqual(parsed.sender_name, "Support Person")
        self.assertEqual(parsed.recipients, ("owner@example.net", "other@example.net"))
        self.assertEqual(parsed.body_text, "Hello from support.")
        self.assertEqual(len(parsed.body_hash), 64)

    def test_thread_key_uses_root_reference(self) -> None:
        first_reply = EmailMessage()
        first_reply["Subject"] = "Re: Shipping problem"
        first_reply["References"] = "<root@example.com> <middle@example.com>"
        first_reply.set_content("First")

        second_reply = EmailMessage()
        second_reply["Subject"] = "Fwd: Re: Shipping problem"
        second_reply["In-Reply-To"] = "<root@example.com>"
        second_reply.set_content("Second")

        first = parse_message(first_reply.as_bytes(), uid="1")
        second = parse_message(second_reply.as_bytes(), uid="2")

        self.assertEqual(first.thread_key, second.thread_key)

    def test_thread_key_falls_back_to_normalized_subject(self) -> None:
        original = EmailMessage()
        original["Subject"] = "Project update"
        original.set_content("First")
        reply = EmailMessage()
        reply["Subject"] = "RE: Fwd: Project update"
        reply.set_content("Second")

        self.assertEqual(
            parse_message(original.as_bytes(), uid="1").thread_key,
            parse_message(reply.as_bytes(), uid="2").thread_key,
        )

    def test_html_fallback_ignores_script_and_style_content(self) -> None:
        message = EmailMessage()
        message.set_content(
            "<html><style>secret-css</style><body><p>Hello</p>"
            "<script>steal()</script><div>World</div></body></html>",
            subtype="html",
        )

        body = extract_body(message)

        self.assertIn("Hello", body)
        self.assertIn("World", body)
        self.assertNotIn("secret-css", body)
        self.assertNotIn("steal", body)

    def test_attachment_text_is_not_treated_as_body(self) -> None:
        message = EmailMessage()
        message.set_content("Visible body")
        message.add_attachment("Hidden attachment", subtype="plain", filename="notes.txt")

        body = extract_body(message)

        self.assertEqual(body, "Visible body")

    def test_headers_are_bounded_and_unsubscribe_token_is_redacted(self) -> None:
        message = EmailMessage()
        for index in range(210):
            message[f"X-Filler-{index}"] = "x" * 100
        message["Authentication-Results"] = "spf=fail; dmarc=fail"
        message["List-Unsubscribe"] = "<https://example.test/private-token>"
        message["Subject"] = "s" * 3_000
        message.set_content("Visible body")

        parsed = parse_message(message.as_bytes(), uid="1")

        self.assertLessEqual(len(parsed.headers), 200)
        self.assertEqual(parsed.headers["list-unsubscribe"], "present")
        self.assertIn("dmarc=fail", parsed.headers["authentication-results"])
        self.assertEqual(len(parsed.subject), 2_000)


if __name__ == "__main__":
    unittest.main()
