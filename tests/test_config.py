from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from mail_agent.config import Settings


class SettingsTests(unittest.TestCase):
    def test_defaults_are_shadow_mode_and_have_no_mutation_allowlist(self) -> None:
        with patch.dict(os.environ, {}, clear=True):
            settings = Settings.from_env(env_file=Path("/nonexistent/.env"))

        self.assertTrue(settings.dry_run)
        self.assertEqual(settings.allowed_destinations, frozenset())
        self.assertEqual(settings.classifier, "heuristic")
        self.assertEqual(settings.route_threshold, 0.85)
        self.assertIsNone(settings.imap_password)

    def test_dotenv_values_are_literal_and_environment_wins(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            env_path = Path(directory) / ".env"
            env_path.write_text(
                "MAIL_AGENT_IMAP_PASSWORD='literal$VALUE!#'\n"
                "MAIL_AGENT_IMAP_USER=from-file\n"
                "MAIL_AGENT_ALLOWED_DESTINATIONS=Marketing, Support\n",
                encoding="utf-8",
            )
            with patch.dict(
                os.environ,
                {"MAIL_AGENT_IMAP_USER": "from-environment"},
                clear=True,
            ):
                settings = Settings.from_env(env_file=env_path)

        self.assertEqual(settings.imap_user, "from-environment")
        self.assertEqual(settings.imap_password, "literal$VALUE!#")
        self.assertEqual(settings.allowed_destinations, frozenset({"Marketing", "Support"}))

    def test_invalid_boolean_fails_closed(self) -> None:
        with patch.dict(os.environ, {"MAIL_AGENT_DRY_RUN": "perhaps"}, clear=True):
            with self.assertRaisesRegex(ValueError, "must be a boolean"):
                Settings.from_env(env_file=Path("/nonexistent/.env"))

    def test_missing_bridge_credentials_have_actionable_error(self) -> None:
        with patch.dict(os.environ, {}, clear=True):
            settings = Settings.from_env(env_file=Path("/nonexistent/.env"))

        with self.assertRaisesRegex(ValueError, "Bridge IMAP credentials are missing"):
            settings.require_imap_credentials()


if __name__ == "__main__":
    unittest.main()
