"""Offline checks of the skill texts: agents follow them literally, so wrong API facts are bugs."""
from __future__ import annotations

import re
import unittest
from collections.abc import Iterator
from pathlib import Path

import helpers

SKILLS = helpers.ROOT / "skills"

# The argument list right after mailings_update (prose, JSON or a python call) with a scheduling field.
SCHEDULE_IN_UPDATE = re.compile(r"mailings_update`?[\s\"',]*[({][^)}]*sent(At|Timezone)")


def skill_files() -> Iterator[tuple[Path, str]]:
    for path in sorted(SKILLS.rglob("*")):
        if path.suffix in {".md", ".py", ".json", ".html"}:
            yield path.relative_to(helpers.ROOT), path.read_text(encoding="utf-8")


class MailingApiTests(unittest.TestCase):
    def test_schedule_is_never_passed_to_mailings_update(self) -> None:
        bad = [str(p) for p, text in skill_files() if SCHEDULE_IN_UPDATE.search(text)]
        self.assertEqual(bad, [])

    def test_every_text_about_mailings_update_names_mailings_send(self) -> None:
        bad = [str(p) for p, text in skill_files() if "mailings_update" in text and "mailings_send" not in text]
        self.assertEqual(bad, [])

    def test_tool_list_names_mailings_send(self) -> None:
        text = (SKILLS / "chatplace-funnels" / "references" / "mcp-tools.md").read_text(encoding="utf-8")
        self.assertIn("mailings_send", text)


class BannerRuleTests(unittest.TestCase):
    def test_instagram_direct_picture_is_square_in_both_skills(self) -> None:
        for name in ("instagram-codewords", "funnel-banners"):
            text = (SKILLS / name / "SKILL.md").read_text(encoding="utf-8")
            self.assertIn("1080x1080", text, name)
            self.assertIn("16:9 обрезается", text, name)

    def test_no_reference_to_a_banner_skill_that_does_not_exist(self) -> None:
        for path in (helpers.ROOT / "README.md", SKILLS / "funnel-banners" / "SKILL.md"):
            text = path.read_text(encoding="utf-8")
            self.assertNotIn("instagram-superpowers", text, path.name)
            self.assertNotIn("скилл баннеров", text.lower(), path.name)
            self.assertNotIn("скилл генерации баннеров", text, path.name)


class FormTypeRuleTests(unittest.TestCase):
    """ChatPlace rejects formType «template» in a Telegram bot, so the rule must name the exception."""

    def test_rule_and_checklist_limit_form_type_to_instagram(self) -> None:
        text = (SKILLS / "chatplace-funnels" / "SKILL.md").read_text(encoding="utf-8")
        self.assertIn("в Telegram поле `formType` не передавайте", text)
        self.assertIn("Template form type is only available for Instagram bots", text)
        checklist = text.split("## Чек-лист перед запуском", 1)[1].split("\n## ", 1)[0]
        self.assertIn("Instagram", checklist)
        self.assertIn("Telegram – без `formType`", checklist)




    def test_quick_setup_rule_and_tool_list_limit_form_types_to_instagram(self) -> None:
        skill = (SKILLS / "chatplace-funnels" / "SKILL.md").read_text(encoding="utf-8")
        rule = skill.split("\n2. **", 1)[1].split("\n3. **", 1)[0]
        self.assertIn("Instagram", rule)
        tools = (SKILLS / "chatplace-funnels" / "references" / "mcp-tools.md").read_text(encoding="utf-8")
        row = next(line for line in tools.splitlines() if "_set_form_type" in line)
        self.assertIn("только Instagram", row)


class StartMenuTests(unittest.TestCase):
    def test_start_menu_buttons_can_be_pressed_again(self) -> None:
        text = (SKILLS / "telegram-broadcast" / "SKILL.md").read_text(encoding="utf-8")
        menu = text.split("## Меню бота на `/start`", 1)[1].split("\n## ", 1)[0]
        self.assertIn("multipleClick: true", menu)


class SellingCopyTests(unittest.TestCase):
    """The skill was made from an internal one: nothing internal may stay in the public text."""

    def test_no_internal_data_and_no_outside_skills(self) -> None:
        text = (SKILLS / "selling-copy" / "SKILL.md").read_text(encoding="utf-8")
        # Generic shapes only: listing internal names here would publish them.
        for pattern in (r"\d\s?₽", r"@\w+bot\b", r"~/|\.\./", r"\bmsgs?\s?\d", r"\b\d{1,2}\.\d{2}\b"):
            self.assertIsNone(re.search(pattern, text, re.IGNORECASE), pattern)
        self.assertIn("владелец", text.lower())
        for name in re.findall(r"скилл[а-я]* `([a-z][a-z-]+)`", text):
            self.assertTrue((SKILLS / name / "SKILL.md").is_file(), name)


class TariffTests(unittest.TestCase):
    def test_readme_names_the_plan_for_api_and_sends_to_the_cabinet(self) -> None:
        readme = (helpers.ROOT / "README.md").read_text(encoding="utf-8")
        self.assertIn("Active Pro or Premium subscription required", readme)
        self.assertIn("проверьте в кабинете", readme)
        self.assertIn("## Место в системе", readme)


if __name__ == "__main__":
    unittest.main()
