import unittest

from app.services import content


class ContentLinkRenderingTests(unittest.TestCase):
    def test_render_links_includes_startup_resources(self):
        rendered = content.render_links(
            "https://chatgpt.example/startup",
            "https://gemini.example/startup",
            "https://github.example/claude-skills",
        )

        self.assertIn("ChatGPT Startup Assistant: https://chatgpt.example/startup", rendered)
        self.assertIn("Gemini Assistant: https://gemini.example/startup", rendered)
        self.assertIn(
            "Claude Skills for Startup Founders: https://github.example/claude-skills",
            rendered,
        )

    def test_assemble_message_appends_all_links(self):
        bundle = content.ContentBundle(
            welcome_text="Welcome",
            template_text="Template",
            link_block_text="Use our assistants:",
            gpt_system_prompt="Prompt",
            gpt_link="https://chatgpt.example/startup",
            gemini_link="https://gemini.example/startup",
            claude_skills_link="https://github.example/claude-skills",
        )

        message = content.assemble_message("Body", bundle)

        self.assertIn("Body", message)
        self.assertIn("Use our assistants:", message)
        self.assertIn("ChatGPT Startup Assistant:", message)
        self.assertIn("Gemini Assistant:", message)
        self.assertIn("Claude Skills for Startup Founders:", message)
