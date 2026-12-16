"""Regression coverage for transcript scaffolding removal."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))
from relay.clean import strip_scaffolding


class StripScaffoldingTests(unittest.TestCase):
    def test_plain_unicode_and_long_logs_only_trim_edges(self):
        body = "会话 ｟＜例子＞｠\n\n\n" + ("synthetic tool output\n" * 5000).rstrip()
        self.assertEqual(strip_scaffolding("\u00a0" + body + "\u3000\n"), body)
        self.assertEqual(strip_scaffolding(" \t\n"), "")
        self.assertEqual(strip_scaffolding(""), "")

    def test_cleans_mixed_markup_without_removing_regular_text(self):
        self.assertEqual(
            strip_scaffolding("  <SYSTEM-REMINDER>drop</SYSTEM-REMINDER>\n\n\n"
                              "<user_query>1 < 3</user_query> <unknown>keep</unknown>  "),
            "1 < 3 <unknown>keep</unknown>",
        )
        self.assertEqual(strip_scaffolding("x\n\n\n1 < 3"), "x\n\n\n1 < 3")
        self.assertEqual(strip_scaffolding("x<system-reminder>unfinished"), "xunfinished")

    def test_does_not_invoke_overridden_string_methods(self):
        class UnusualText(str):
            def __contains__(self, value):
                raise AssertionError("unexpected contains")

            def strip(self):
                raise AssertionError("unexpected strip")

        self.assertEqual(strip_scaffolding(UnusualText(" plain ")), "plain")
        with self.assertRaises(TypeError):
            strip_scaffolding(b"invalid bytes")
