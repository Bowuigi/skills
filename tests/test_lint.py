from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
LINT_SCRIPT = REPO_ROOT / "bow-communication" / "scripts" / "lint.py"
SCRIPTS_DIR = LINT_SCRIPT.parent

if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

try:
    import lint  # type: ignore[import-not-found]
except ImportError:
    lint = None  # type: ignore[assignment]


COM_RULES = (
    "com/em-dash",
    "com/flattery",
    "com/fake-empathy",
    "com/not-x-its-y",
    "com/closing-recap",
    "com/long-list-item",
    "com/round-size",
    "com/round-recommendation",
)


def run_cli(
    *args: str,
    stdin: str | None = None,
    cwd: Path | None = None,
    isolated: bool = False,
) -> subprocess.CompletedProcess[str]:
    cmd = [sys.executable]
    if isolated:
        cmd.extend(["-I", "-S"])
    cmd.extend([str(LINT_SCRIPT), *args])
    return subprocess.run(
        cmd,
        input=stdin,
        text=True,
        capture_output=True,
        cwd=str(cwd or REPO_ROOT),
    )


class LintUnitTestCase(unittest.TestCase):
    def setUp(self) -> None:
        if lint is None:
            self.fail(f"Expected module at {LINT_SCRIPT} does not exist yet")


class TestComRules(LintUnitTestCase):
    def test_com_rules_positive_and_negative(self) -> None:
        twenty_six_words = " ".join(f"word{i}" for i in range(1, 27))
        twenty_five_words = " ".join(f"word{i}" for i in range(1, 26))
        five_questions = "\n\n".join(
            f"❓ **Q{i}** - **Topic {i}**: Pick one?\n\n➡️ Option A"
            for i in range(1, 6)
        )
        four_questions = "\n\n".join(
            f"❓ **Q{i}** - **Topic {i}**: Pick one?\n\n➡️ Option A"
            for i in range(1, 5)
        )

        cases = [
            (
                "com/em-dash",
                "error",
                "Use plain sentences — like this.",
                "Use plain sentences, like this.",
            ),
            (
                "com/flattery",
                "error",
                "Great question! Here is the answer.",
                "Here is the answer to your question.",
            ),
            (
                "com/fake-empathy",
                "error",
                "I'm terribly sorry about the delay.",
                "The build failed because the file is missing.",
            ),
            (
                "com/not-x-its-y",
                "warning",
                "It's not a workaround, it's the core design.",
                "It is not ready yet. We need one more check.",
            ),
            (
                "com/closing-recap",
                "warning",
                "First paragraph.\n\nIn summary, all checks passed.",
                "In summary, we updated the parser.\n\nRun the tests next.",
            ),
            (
                "com/long-list-item",
                "warning",
                f"- {twenty_six_words}.",
                f"- {twenty_five_words}.\n  - Nested sub-item with extra words here.",
            ),
            (
                "com/round-size",
                "error",
                five_questions,
                four_questions,
            ),
            (
                "com/round-recommendation",
                "error",
                "❓ **Q1** - **Scope**: Pick one?\n\n❓ **Q2** - **Mode**: Pick two?\n\n➡️ Fast\n",
                "❓ **Q1** - **Scope**: Pick one?\n\n➡️ Option A\n",
            ),
        ]

        for rule_id, expected_sev, bad_text, good_text in cases:
            with self.subTest(rule=rule_id, case="positive"):
                findings = lint.lint_text(bad_text, profile="chat")
                matching = [f for f in findings if f.rule == rule_id]
                self.assertTrue(
                    matching,
                    f"Expected {rule_id} in {findings!r} for {bad_text!r}",
                )
                self.assertEqual(matching[0].severity, expected_sev)

            with self.subTest(rule=rule_id, case="negative"):
                findings = lint.lint_text(good_text, profile="chat")
                matching = [f for f in findings if f.rule == rule_id]
                self.assertEqual(
                    matching,
                    [],
                    f"Did not expect {rule_id} in {findings!r} for {good_text!r}",
                )

    def test_com_flattery_and_empathy_variants(self) -> None:
        positive_variants = [
            ("com/flattery", "You're absolutely right about that timeout."),
            ("com/flattery", "I hope this helps with your task."),
            ("com/fake-empathy", "Sorry for any inconvenience caused."),
            ("com/fake-empathy", "I understand how frustrating that error is."),
            ("com/not-x-its-y", "It is not just faster, but also smaller."),
            ("com/closing-recap", "First line.\n\n**To recap**: all done."),
            ("com/round-recommendation", "❓ **Q1** - **Only**: Pick one?\n"),
        ]
        for rule_id, text in positive_variants:
            with self.subTest(rule=rule_id, text=text):
                rules = {f.rule for f in lint.lint_text(text, profile="chat")}
                self.assertIn(rule_id, rules)


class TestMaskingAndColumns(LintUnitTestCase):
    def test_banned_patterns_masked_in_non_prose_spans(self) -> None:
        masked_cases = [
            (
                "frontmatter",
                "---\ntitle: Great question — test\n---\n\nPlain prose.\n",
            ),
            (
                "fenced_code",
                "Example:\n\n```sh\necho 'Great question — sorry for any inconvenience'\n```\n",
            ),
            (
                "nested_list_fenced_code",
                "- Outer item:\n\n    ```text\n    Great question — it's not X, it's Y.\n    ```\n",
            ),
            (
                "inline_code",
                "Check `Great question — sorry for any inconvenience` in the log.",
            ),
            (
                "bare_url",
                "See https://example.com/Great-question—path for details.",
            ),
            (
                "autolink",
                "See <https://example.com/Great-question—path> for details.",
            ),
            (
                "link_target",
                "Read [the guide](https://example.com/Great-question—path) first.",
            ),
            (
                "html_comment",
                "Plain prose.\n<!-- Great question — sorry for any inconvenience -->\n",
            ),
        ]

        for name, text in masked_cases:
            with self.subTest(span=name):
                findings = lint.lint_text(text, profile="chat")
                self.assertEqual(findings, [], f"Expected no findings for {name}: {findings!r}")

    def test_visible_link_text_is_checked(self) -> None:
        text = "Read [Great question — details](https://example.com/ok) now."
        findings = lint.lint_text(text, profile="chat")
        rules = {f.rule for f in findings}
        self.assertIn("com/flattery", rules)
        self.assertIn("com/em-dash", rules)

    def test_column_accuracy_after_masked_spans(self) -> None:
        cases = [
            ("after_inline_code", "Run `echo hello world` — now."),
            ("after_inline_link", "See [the reference guide](https://example.com/a/b/c) — now."),
            ("after_bare_url", "Open https://example.com/very/long/path — now."),
            ("inside_link_text", "Read [hello — world](https://example.com/ok) now."),
        ]
        for name, line in cases:
            with self.subTest(case=name):
                findings = lint.lint_text(line, profile="chat")
                em_findings = [f for f in findings if f.rule == "com/em-dash"]
                self.assertEqual(len(em_findings), 1, f"Expected 1 em-dash finding: {findings!r}")
                expected_col = line.index("—") + 1
                self.assertEqual(em_findings[0].line, 1)
                self.assertEqual(em_findings[0].col, expected_col)

    def test_list_continuation_after_fence_and_indent_not_masked_as_indented_code(self) -> None:
        with self.subTest(case="nested_list_continuation_after_fence"):
            nested_continuation = (
                "- Outer item:\n"
                "\n"
                "  - Nested item:\n"
                "\n"
                "    ```sh\n"
                "    should would may — e.g.\n"
                "    ```\n"
                "\n"
                "    Continuation prose after fence should trigger.\n"
            )
            findings = lint.lint_text(nested_continuation, profile="doc")
            self.assertEqual(
                [(f.line, f.rule) for f in findings],
                [(9, "ste/modal")],
                f"Expected only line 9 ste/modal, got {findings!r}",
            )

        with self.subTest(case="four_space_list_continuation"):
            four_space_cont = (
                "- First item.\n"
                "\n"
                "    Second paragraph of item should trigger.\n"
            )
            cont_findings = lint.lint_text(four_space_cont, profile="doc")
            self.assertIn(
                (3, "ste/modal"),
                [(f.line, f.rule) for f in cont_findings],
                f"Expected line 3 ste/modal in {cont_findings!r}",
            )

        with self.subTest(case="six_space_indented_code_under_list"):
            six_space_code = (
                "- First item.\n"
                "\n"
                "      should not trigger inside indented code\n"
            )
            self.assertEqual(
                [f for f in lint.lint_text(six_space_code, profile="doc") if f.rule == "ste/modal"],
                [],
            )


class TestWordCounterAndSentenceSplitter(LintUnitTestCase):
    def test_count_words_ste_rules(self) -> None:
        cases = [
            ("backticked_command", "Run `git status --short` now.", 3),
            ("parenthetical", "Check the log (see the appendix for details) first.", 5),
            ("double_quoted_string", 'Type "hello world again" here.', 3),
            ("number_unit_attached", "Wait 200ms before retry.", 4),
            ("number_unit_spaced", "Wait 200 ms before retry.", 4),
            ("hyphenated_word", "Use state-of-the-art tools.", 3),
        ]
        for name, text, expected in cases:
            with self.subTest(case=name, text=text):
                self.assertEqual(lint.count_words(text), expected)

    def test_split_sentences_abbreviations_and_lists(self) -> None:
        no_split_cases = [
            ("e.g.", "Use a tool, e.g. Python, to run tests."),
            ("i.e.", "Pick one, i.e. Option A, first."),
            ("etc.", "Bring pens, paper, etc. Today works."),
            ("vs.", "Compare A vs. B in the table."),
            ("initials", "We test U.S. Dollars daily."),
        ]
        for name, text in no_split_cases:
            with self.subTest(case=name):
                sentences = lint.split_sentences(text)
                self.assertEqual(len(sentences), 1, f"Unexpected split for {name}: {sentences!r}")

        lead_in_and_list = "Run these steps:\n- First item.\n- Second item."
        sentences = lint.split_sentences(lead_in_and_list)
        self.assertEqual(len(sentences), 3, f"Expected 3 sentences: {sentences!r}")


class TestSuppressions(LintUnitTestCase):
    def test_disable_next_line_and_missing_reason(self) -> None:
        text = (
            "<!-- bow-lint-disable-next-line com/em-dash: intentional example -->\n"
            "Great question — first line.\n"
            "Third line — not suppressed.\n"
        )
        findings = lint.lint_text(text, profile="chat")
        by_line_rule = {(f.line, f.rule) for f in findings}
        self.assertNotIn((2, "com/em-dash"), by_line_rule)
        self.assertIn((2, "com/flattery"), by_line_rule)
        self.assertIn((3, "com/em-dash"), by_line_rule)
        self.assertNotIn("lint/suppress-reason", {f.rule for f in findings})

        no_reason = (
            "<!-- bow-lint-disable-next-line com/em-dash -->\n"
            "Suppressed — here.\n"
        )
        findings_no_reason = lint.lint_text(no_reason, profile="chat")
        rules_no_reason = {(f.line, f.rule, f.severity) for f in findings_no_reason}
        self.assertNotIn("com/em-dash", {f.rule for f in findings_no_reason})
        self.assertIn((1, "lint/suppress-reason", "warning"), rules_no_reason)

    def test_disable_enable_block_and_disable_file(self) -> None:
        block_text = (
            "<!-- bow-lint-disable com/em-dash: block demo -->\n"
            "Inside — block.\n"
            "Great question inside block.\n"
            "<!-- bow-lint-enable com/em-dash -->\n"
            "After — enable.\n"
            "<!-- bow-lint-disable com/em-dash, com/flattery: multi-rule demo -->\n"
            "Suppressed — both. Great question.\n"
            "<!-- bow-lint-enable -->\n"
            "Re-enabled — again.\n"
        )
        findings = lint.lint_text(block_text, profile="chat")
        by_line_rule = {(f.line, f.rule) for f in findings}
        self.assertNotIn((2, "com/em-dash"), by_line_rule)
        self.assertIn((3, "com/flattery"), by_line_rule)
        self.assertIn((5, "com/em-dash"), by_line_rule)
        self.assertNotIn((7, "com/em-dash"), by_line_rule)
        self.assertNotIn((7, "com/flattery"), by_line_rule)
        self.assertIn((9, "com/em-dash"), by_line_rule)
        self.assertNotIn("lint/suppress-reason", {f.rule for f in findings})

        file_text = (
            "Before — comment.\n"
            "<!-- bow-lint-disable-file com/em-dash: file demo -->\n"
            "After — comment.\n"
            "Great question.\n"
        )
        file_findings = lint.lint_text(file_text, profile="chat")
        file_rules = {f.rule for f in file_findings}
        self.assertNotIn("com/em-dash", file_rules)
        self.assertIn("com/flattery", file_rules)


class TestProfilesAndConfig(LintUnitTestCase):
    def test_detect_profile(self) -> None:
        self.assertEqual(lint.detect_profile("-"), "chat")
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            skill_dir = root / "my-skill"
            nested_dir = skill_dir / "references"
            doc_dir = root / "docs"
            nested_dir.mkdir(parents=True)
            doc_dir.mkdir(parents=True)

            skill_md = skill_dir / "SKILL.md"
            agents_md = root / "AGENTS.md"
            claude_md = root / "CLAUDE.md"
            sibling_md = skill_dir / "guide.md"
            nested_md = nested_dir / "notes.md"
            doc_md = doc_dir / "readme.md"

            for p in (skill_md, agents_md, claude_md, sibling_md, nested_md, doc_md):
                p.write_text("# Heading\n", encoding="utf-8")

            self.assertEqual(lint.detect_profile(skill_md), "skill")
            self.assertEqual(lint.detect_profile(agents_md), "skill")
            self.assertEqual(lint.detect_profile(claude_md), "skill")
            self.assertEqual(lint.detect_profile(sibling_md), "skill")
            self.assertEqual(lint.detect_profile(nested_md), "skill")
            self.assertEqual(lint.detect_profile(doc_md), "doc")


class TestCli(unittest.TestCase):
    def test_list_rules_isolated(self) -> None:
        res = run_cli("--list-rules", isolated=True)
        self.assertEqual(res.returncode, 0, res.stderr)
        for rule_id in ("lint/suppress-reason", *COM_RULES):
            self.assertIn(rule_id, res.stdout)

    def test_stdin_exit_codes_and_output(self) -> None:
        clean = run_cli("-", stdin="Plain sentence.\n")
        self.assertEqual(clean.returncode, 0, clean.stderr)

        warn_only = run_cli("-", stdin="First line.\n\nIn summary, done.\n")
        self.assertEqual(warn_only.returncode, 0, warn_only.stderr)
        self.assertIn("com/closing-recap", warn_only.stdout)

        err = run_cli("-", stdin="Great question — it is fine.\n")
        self.assertEqual(err.returncode, 1, err.stderr)
        self.assertIn("com/flattery", err.stdout)
        self.assertIn("com/em-dash", err.stdout)

    def test_usage_error_exit_code_2(self) -> None:
        self.assertTrue(LINT_SCRIPT.exists(), f"Missing {LINT_SCRIPT}")
        for args in (
            ("--unknown-option",),
            ("--format", "xml", "-"),
            ("--profile", "bogus", "-"),
            ("does-not-exist.md",),
        ):
            with self.subTest(args=args):
                res = run_cli(*args, stdin="Hello.\n")
                self.assertEqual(res.returncode, 2)

    def test_json_format(self) -> None:
        res = run_cli("--format", "json", "-", stdin="Hello — world.\n")
        self.assertEqual(res.returncode, 1, res.stderr)
        data = json.loads(res.stdout)
        self.assertIsInstance(data, list)
        self.assertEqual(len(data), 1)
        finding = data[0]
        self.assertEqual(
            set(finding.keys()),
            {"path", "line", "col", "severity", "rule", "message", "fix"},
        )
        self.assertEqual(finding["path"], "-")
        self.assertEqual(finding["line"], 1)
        self.assertEqual(finding["col"], 7)
        self.assertEqual(finding["severity"], "error")
        self.assertEqual(finding["rule"], "com/em-dash")

        empty = run_cli("--format", "json", "-", stdin="Clean line.\n")
        self.assertEqual(empty.returncode, 0, empty.stderr)
        self.assertEqual(json.loads(empty.stdout), [])

    def test_parent_bow_lint_json_and_explicit_config(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            sub = root / "nested" / "sub"
            sub.mkdir(parents=True)
            target = sub / "note.md"
            target.write_text("Hello — world.\n", encoding="utf-8")

            cfg = root / ".bow-lint.json"
            cfg.write_text(json.dumps({"disable": ["com/em-dash"]}), encoding="utf-8")

            res = run_cli(str(target), cwd=root)
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)

            custom_cfg = root / "custom.json"
            custom_cfg.write_text(json.dumps({"disable": []}), encoding="utf-8")
            res_custom = run_cli("--config", str(custom_cfg), str(target), cwd=root)
            self.assertEqual(res_custom.returncode, 1, res_custom.stdout + res_custom.stderr)
            self.assertIn("com/em-dash", res_custom.stdout)

            bad_cfg = root / "bad.json"
            bad_cfg.write_text("{not valid json", encoding="utf-8")
            res_bad = run_cli("--config", str(bad_cfg), str(target), cwd=root)
            self.assertEqual(res_bad.returncode, 2)

            wrong_type_cfg = root / "wrong_type.json"
            wrong_type_cfg.write_text(json.dumps({"disable": "com/em-dash"}), encoding="utf-8")
            res_wrong_type = run_cli("--config", str(wrong_type_cfg), str(target), cwd=root)
            self.assertEqual(res_wrong_type.returncode, 2)

            cfg.write_text("{malformed", encoding="utf-8")
            res_parent_bad = run_cli(str(target), cwd=root)
            self.assertEqual(res_parent_bad.returncode, 2)


class TestSteRules(LintUnitTestCase):
    def test_ste_rules_positive_and_negative(self) -> None:
        seven_sentences = " ".join(f"Sentence {i} works." for i in range(1, 8))
        six_sentences = " ".join(f"Sentence {i} works." for i in range(1, 7))
        twenty_six_words = " ".join(f"word{i}" for i in range(1, 27)) + "."
        twenty_five_words = " ".join(f"word{i}" for i in range(1, 26)) + "."

        cases = [
            (
                "ste/contraction",
                "error",
                "It's ready and you'll see.",
                "The user's file is ready.",
            ),
            (
                "ste/perfect-tense",
                "error",
                "The build has been slow.",
                "The build is slow.",
            ),
            (
                "ste/perfect-tense-guess",
                "warning",
                "The task has completed today.",
                "The box has red paint.",
            ),
            (
                "ste/modal",
                "error",
                "You should check the logs.",
                "In May 2025, check the logs on May 5.",
            ),
            (
                "ste/progressive-passive",
                "error",
                "The table is being rebuilt.",
                "The database rebuilds the table.",
            ),
            (
                "ste/ing-clause",
                "error",
                "Set the flag, making restarts unnecessary.",
                "Set the flag. Restarts are not necessary.",
            ),
            (
                "ste/ing-clause-guess",
                "warning",
                "The job stopped, failing the check.",
                "We read logs, during morning builds.",
            ),
            (
                "ste/semicolon",
                "error",
                "Stop the server; delete the cache.",
                "Use &amp; and &lt; here.",
            ),
            (
                "ste/latin-abbr",
                "error",
                "Use a tool, e.g. Python.",
                "Use a tool, for example Python.",
            ),
            (
                "ste/filler",
                "error",
                "This simply runs fast.",
                "We use a just-in-time compiler.",
            ),
            (
                "ste/word-swap",
                "error",
                "We leverage this tool since it works.",
                "We use this tool since 2024.",
            ),
            (
                "ste/above-below",
                "error",
                "Read the example below.",
                "Read the example that follows.",
            ),
            (
                "ste/complete-adj",
                "error",
                "The migration is complete.",
                "The migration completed.",
            ),
            (
                "ste/trailing-condition",
                "warning",
                "Read the log if the build fails.",
                "If the build fails, read the log as if nothing changed.",
            ),
            (
                "ste/sentence-length",
                "error",
                twenty_six_words,
                twenty_five_words,
            ),
            (
                "ste/paragraph-length",
                "error",
                seven_sentences,
                six_sentences,
            ),
            (
                "ste/list-item-case",
                "error",
                "Run:\n- start the server.\n",
                "Run:\n- Start the server.\n- `start` is a command.\n",
            ),
            (
                "ste/list-item-punct",
                "error",
                "Items:\n- First item,\n- Second item.\n",
                "Items:\n- First item\n- Second item.\n",
            ),
            (
                "ste/list-lead-in",
                "warning",
                "Run these steps.\n\n- First step.\n",
                "Run these steps:\n\n- First step.\n",
            ),
            (
                "ste/synonym-rotation",
                "error",
                "Check the file. Verify the output.",
                "Check the file. Check the output.",
            ),
            (
                "ste/spelling",
                "error",
                "Check the colour and behaviour.",
                "Check the color and behavior.",
            ),
            (
                "ste/phrasal-verb",
                "warning",
                "Set up the service now.",
                "Configure the service at this time.",
            ),
            (
                "ste/passive-guess",
                "warning",
                "The file is written to disk.",
                "The box is red.",
            ),
        ]

        for rule_id, expected_sev, bad_text, good_text in cases:
            with self.subTest(rule=rule_id, case="positive"):
                findings = lint.lint_text(bad_text, profile="doc")
                matching = [f for f in findings if f.rule == rule_id]
                self.assertTrue(matching, f"Expected {rule_id} in {findings!r} for {bad_text!r}")
                self.assertEqual(matching[0].severity, expected_sev)

            with self.subTest(rule=rule_id, case="negative"):
                findings = lint.lint_text(good_text, profile="doc")
                matching = [f for f in findings if f.rule == rule_id]
                self.assertEqual(matching, [], f"Unexpected {rule_id} in {findings!r} for {good_text!r}")

    def test_ste_strict_verb_positive_and_negative(self) -> None:
        strict_cfg = lint.Config(strict=True)
        non_strict_cfg = lint.Config(strict=False)

        self.assertEqual(
            [f for f in lint.lint_text("Check the file.", profile="doc", config=non_strict_cfg) if f.rule == "ste/strict-verb"],
            [],
        )

        bad_findings = [
            f
            for f in lint.lint_text("Verify the output and display it.", profile="doc", config=strict_cfg)
            if f.rule == "ste/strict-verb"
        ]
        self.assertGreaterEqual(len(bad_findings), 2)
        self.assertTrue(all(f.severity == "error" for f in bad_findings))

        noun_safe = "Do a check after a dry run at present."
        self.assertEqual(
            [f for f in lint.lint_text(noun_safe, profile="doc", config=strict_cfg) if f.rule == "ste/strict-verb"],
            [],
        )

    def test_ste_edge_cases_and_no_nested_list_ban(self) -> None:
        # Contraction on "it's" must emit once, not twice.
        contractions = [f for f in lint.lint_text("It's working.", profile="doc") if f.rule == "ste/contraction"]
        self.assertEqual(len(contractions), 1)

        # Parenthetical and quoted pattern violations must still be caught on masked_lines.
        paren_findings = lint.lint_text('Check (RDS, Cloud SQL, etc.) and "should" first.', profile="doc")
        paren_rules = {f.rule for f in paren_findings}
        self.assertIn("ste/latin-abbr", paren_rules)
        self.assertIn("ste/modal", paren_rules)

        # STE 4.3 nested lists are intentionally allowed.
        nested_list = "Steps:\n- Outer item.\n  - Inner item.\n"
        self.assertEqual(lint.lint_text(nested_list, profile="doc"), [])

        # Lead-in after heading or separated by suppression comment works cleanly.
        heading_list = "## Steps\n\n- First item.\n"
        self.assertEqual(
            [f for f in lint.lint_text(heading_list, profile="doc") if f.rule == "ste/list-lead-in"],
            [],
        )

        # Emphasis boundaries must split sentences cleanly so ste/sentence-length does not merge them.
        emphasized_sentences = (
            "**Before:** Get the API key from the dashboard under Settings and save the token carefully.\n"
            "**After:** Put the API key into the client settings file and run the validation command now.\n\n"
            "> **Connection timeouts.** If the tool stops with an error, examine the host port and firewall rules carefully now.\n"
        )
        self.assertEqual(
            [f for f in lint.lint_text(emphasized_sentences, profile="doc") if f.rule == "ste/sentence-length"],
            [],
        )

        # Blockquote numbered list item starting with "If ..." must not trigger ste/trailing-condition on "2.".
        blockquote_list = "> 2. If the database is managed, make sure that it works.\n"
        self.assertEqual(
            [f for f in lint.lint_text(blockquote_list, profile="doc") if f.rule == "ste/trailing-condition"],
            [],
        )

    def test_ste_trailing_condition_tuning(self) -> None:
        clean_cases = [
            ("done_when_plain", "Done when all checks pass."),
            ("done_when_colon", "Done when: all checks pass."),
            ("done_when_list_item", "- Done when all checks pass."),
            ("parenthetical_if", "Run the test (if possible)."),
            ("parenthetical_nested_if", "Write why it is needed (if that matters)."),
            ("quoted_if", 'Write "if failed" in the log.'),
            (
                "period_in_quote_then_condition_first",
                'Write "Done when confirmed." When the user confirms, continue.',
            ),
            (
                "period_in_parens_then_condition_first",
                "Check logs (see notes.) When ready, continue.",
            ),
        ]
        for name, text in clean_cases:
            with self.subTest(case=name):
                tc = [f for f in lint.lint_text(text, profile="doc") if f.rule == "ste/trailing-condition"]
                self.assertEqual(tc, [], f"Unexpected ste/trailing-condition for {name}: {tc!r}")

        custom_cfg = lint.Config(done_marker="Ready when")
        self.assertEqual(
            [
                f
                for f in lint.lint_text("Ready when all checks pass.", profile="doc", config=custom_cfg)
                if f.rule == "ste/trailing-condition"
            ],
            [],
        )

        flagged_cases = [
            ("done_whenever_with_if", "Done whenever you run tests if it fails.", "if", None),
            ("done_marker_boundary", "Doneness when all checks pass.", "when", lint.Config(done_marker="Done")),
            ("trailing_if_after_done_when", "Done when the user confirms if the build succeeds.", "if", None),
            ("trailing_when_after_done_when", "Done when: the check runs when ready.", "when", None),
            (
                "period_in_quote_then_trailing_when",
                'Write "Done when confirmed." Continue when the user confirms.',
                "when",
                None,
            ),
        ]
        for name, text, expected_tok, cfg in flagged_cases:
            with self.subTest(case=name):
                tc = [f for f in lint.lint_text(text, profile="doc", config=cfg) if f.rule == "ste/trailing-condition"]
                self.assertEqual(len(tc), 1, f"Expected 1 ste/trailing-condition for {name}: {tc!r}")
                self.assertEqual(tc[0].severity, "warning")
                self.assertIn(expected_tok, tc[0].message.lower())
                expected_col = text.rindex(expected_tok) + 1
                self.assertEqual(tc[0].col, expected_col)

    def test_ste_word_swap_repeated_pos_guard(self) -> None:
        adjective_cases = [
            ("after_and", "Use lists, menus, cards, and repeated controls."),
            ("after_with", "Handle the issue with repeated requests."),
            ("after_a", "Delete a repeated line."),
            ("after_for", "Scan for repeated values."),
        ]
        for name, text in adjective_cases:
            with self.subTest(case=name):
                swaps = [f for f in lint.lint_text(text, profile="doc") if f.rule == "ste/word-swap"]
                self.assertEqual(swaps, [], f"Unexpected ste/word-swap for {name}: {swaps!r}")

        verb_cases = [
            ("transitive_the", "They repeated the test.", "repeated"),
            ("end_of_clause", "He tried and repeated.", "repeated"),
            ("transitive_every", "They stopped and repeated every step.", "repeated"),
            ("transitive_your", "She clicked and repeated your command.", "repeated"),
            ("base_imperative", "Repeat the step.", "Repeat"),
        ]
        for name, text, expected_tok in verb_cases:
            with self.subTest(case=name):
                swaps = [f for f in lint.lint_text(text, profile="doc") if f.rule == "ste/word-swap"]
                self.assertEqual(len(swaps), 1, f"Expected 1 ste/word-swap for {name}: {swaps!r}")
                self.assertEqual(swaps[0].severity, "error")
                self.assertIn(expected_tok, swaps[0].message)
                self.assertEqual(swaps[0].col, text.index(expected_tok) + 1)


class TestSteChecklist(LintUnitTestCase):
    def test_checklist_mechanical_rows(self) -> None:
        rows = [
            ("contractions", "You'll see we're ready and haven't failed; it's fine.", "ste/contraction"),
            ("be_perfect", "The task has been slow and had been blocked.", "ste/perfect-tense"),
            ("has_have_ed", "The task has completed cleanly.", "ste/perfect-tense-guess"),
            ("modals", "You should, would, may, might, could, or shall stop.", "ste/modal"),
            ("progressive_passive", "The table is being rebuilt.", "ste/progressive-passive"),
            ("ing_clause", "Run it, making restarts fast.", "ste/ing-clause"),
            ("semicolon", "Run step one; stop there.", "ste/semicolon"),
            ("latin_abbr", "Use tools, i.e. Python, etc.", "ste/latin-abbr"),
            ("filler", "This is simply robust and seamlessly works easily.", "ste/filler"),
            ("trailing_cond", "Read the log when the job fails.", "ste/trailing-condition"),
            ("recurring_conjs", "However, we therefore wait now since it failed.", "ste/word-swap"),
            ("need_have_to", "You need to stop and have to wait.", "ste/word-swap"),
            ("recurring_verbs", "Perform, insert, reach, avoid, and repeat acceptable limits.", "ste/word-swap"),
            ("above_below", "Check the section above and the example below.", "ste/above-below"),
            ("complete_adj", "The steps are complete.", "ste/complete-adj"),
        ]
        for row_name, text, expected_rule in rows:
            with self.subTest(row=row_name, rule=expected_rule):
                rules = {f.rule for f in lint.lint_text(text, profile="doc")}
                self.assertIn(expected_rule, rules, f"Row {row_name} did not trigger {expected_rule}")


class TestSteSentenceLengthAndSynonyms(LintUnitTestCase):
    def test_sentence_length_budgets_and_exclusions(self) -> None:
        desc_26 = " ".join(f"word{i}" for i in range(1, 27)) + "."
        findings_26 = [f for f in lint.lint_text(desc_26, profile="doc") if f.rule == "ste/sentence-length"]
        self.assertEqual(len(findings_26), 1)
        self.assertEqual(findings_26[0].severity, "error")

        num_21 = "Steps:\n1. " + " ".join(f"word{i}" for i in range(1, 22)) + ".\n"
        findings_21 = [f for f in lint.lint_text(num_21, profile="doc") if f.rule == "ste/sentence-length"]
        self.assertEqual(len(findings_21), 1)
        self.assertEqual(findings_21[0].severity, "warning")

        cmd_25 = (
            "Run `sqlpipe run --config sqlpipe.yaml --timeout 30 --verbose` "
            + " ".join(f"word{i}" for i in range(1, 24))
            + "."
        )
        self.assertEqual(
            [f for f in lint.lint_text(cmd_25, profile="doc") if f.rule == "ste/sentence-length"],
            [],
        )

        excluded = (
            "# " + " ".join(f"head{i}" for i in range(1, 30)) + "\n\n"
            "| Col A | Col B |\n| --- | --- |\n| "
            + " ".join(f"cell{i}" for i in range(1, 30))
            + " | short |\n"
        )
        self.assertEqual(
            [f for f in lint.lint_text(excluded, profile="doc") if f.rule == "ste/sentence-length"],
            [],
        )

    def test_synonym_rotation_builtin_and_config(self) -> None:
        text = "Edit the config file.\nLater, update settings.\nAlso check options.\n"
        findings = [f for f in lint.lint_text(text, profile="doc") if f.rule == "ste/synonym-rotation"]
        self.assertEqual(len(findings), 1)
        self.assertEqual(findings[0].line, 2)
        self.assertIn("config", findings[0].message.lower())
        self.assertIn("1", findings[0].message)

        cfg = lint.Config(synonym_groups=[["deploy", "release", "ship"]])
        custom_text = "Deploy the service.\nThen release the tag.\n"
        custom_findings = [
            f for f in lint.lint_text(custom_text, profile="doc", config=cfg) if f.rule == "ste/synonym-rotation"
        ]
        self.assertEqual(len(custom_findings), 1)
        self.assertEqual(custom_findings[0].line, 2)
        self.assertIn("deploy", custom_findings[0].message.lower())

        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            (root / ".bow-lint.json").write_text(
                json.dumps({"synonymGroups": [["deploy", "release"]]}),
                encoding="utf-8",
            )
            doc = root / "guide.md"
            doc.write_text("Deploy now.\nRelease later.\n", encoding="utf-8")
            res = run_cli(str(doc), cwd=root)
            self.assertEqual(res.returncode, 1)
            self.assertIn("ste/synonym-rotation", res.stdout)

    def test_strict_cli_flag_and_chat_profile_isolation(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            doc = root / "doc.md"
            doc.write_text("Check the file.\n", encoding="utf-8")

            res_default = run_cli(str(doc), cwd=root)
            self.assertEqual(res_default.returncode, 0, res_default.stdout + res_default.stderr)

            res_strict = run_cli("--strict", str(doc), cwd=root)
            self.assertEqual(res_strict.returncode, 1)
            self.assertIn("ste/strict-verb", res_strict.stdout)

        ste_heavy = "It's clear you should check colour; however, e.g. this has been written."
        chat_findings = lint.lint_text(ste_heavy, profile="chat")
        self.assertEqual([f for f in chat_findings if f.rule.startswith("ste/")], [])


class TestAgentRules(LintUnitTestCase):
    def test_agent_frontmatter_and_repo_skills(self) -> None:
        valid = (
            "---\n"
            "name: my-skill\n"
            "description: Build and test packages.\n"
            "metadata:\n"
            "  version: \"1.0\"\n"
            "  name: nested-ignored\n"
            "---\n\n"
            "# my-skill\n"
        )
        self.assertEqual(
            [f for f in lint.lint_text(valid, profile="skill", path="my-skill/SKILL.md") if f.rule == "agent/frontmatter"],
            [],
        )

        # Non-SKILL.md files do not require frontmatter.
        self.assertEqual(
            [f for f in lint.lint_text("# Guide\n", profile="skill", path="my-skill/guide.md") if f.rule == "agent/frontmatter"],
            [],
        )

        bad_cases = [
            ("missing_frontmatter", "# No frontmatter\n", "my-skill/SKILL.md"),
            ("missing_name", "---\ndescription: Valid.\n---\n", "my-skill/SKILL.md"),
            ("missing_desc", "---\nname: my-skill\n---\n", "my-skill/SKILL.md"),
            ("invalid_chars", "---\nname: My_Skill\ndescription: Valid.\n---\n", "My_Skill/SKILL.md"),
            ("dir_mismatch", "---\nname: other-skill\ndescription: Valid.\n---\n", "my-skill/SKILL.md"),
        ]
        for case_name, text, path in bad_cases:
            with self.subTest(case=case_name):
                fm_findings = [f for f in lint.lint_text(text, profile="skill", path=path) if f.rule == "agent/frontmatter"]
                self.assertTrue(fm_findings, f"Expected agent/frontmatter for {case_name}")
                self.assertEqual(fm_findings[0].severity, "error")

        for repo_skill in ("bow-communication/SKILL.md", "bow-feature-plan/SKILL.md"):
            full_path = REPO_ROOT / repo_skill
            content = full_path.read_text(encoding="utf-8")
            with self.subTest(repo_skill=repo_skill):
                fm_findings = [
                    f for f in lint.lint_text(content, profile="skill", path=repo_skill) if f.rule == "agent/frontmatter"
                ]
                self.assertEqual(fm_findings, [], f"Unexpected agent/frontmatter in {repo_skill}: {fm_findings!r}")

        bfp_path = REPO_ROOT / "bow-feature-plan" / "SKILL.md"
        bfp_text = bfp_path.read_text(encoding="utf-8")
        self.assertEqual(
            [
                f
                for f in lint.lint_text(bfp_text, profile="skill", path="bow-feature-plan/SKILL.md")
                if f.rule == "agent/user-invoked-triggers"
            ],
            [],
        )

    def test_agent_description_limit_and_length_and_user_invoked(self) -> None:
        too_long_chars = "a" * 1025
        exact_1024 = "a" * 1024
        self.assertTrue(
            [
                f
                for f in lint.lint_text(
                    f"---\nname: s\ndescription: {too_long_chars}\n---\n",
                    profile="skill",
                    path="s/SKILL.md",
                )
                if f.rule == "agent/description-limit" and f.severity == "error"
            ]
        )
        self.assertEqual(
            [
                f
                for f in lint.lint_text(
                    f"---\nname: s\ndescription: {exact_1024}\n---\n",
                    profile="skill",
                    path="s/SKILL.md",
                )
                if f.rule == "agent/description-limit"
            ],
            [],
        )

        words_61 = " ".join(f"w{i}" for i in range(1, 62))
        words_60 = " ".join(f"w{i}" for i in range(1, 61))
        self.assertTrue(
            [
                f
                for f in lint.lint_text(
                    f"---\nname: s\ndescription: {words_61}\n---\n",
                    profile="skill",
                    path="s/SKILL.md",
                )
                if f.rule == "agent/description-length" and f.severity == "warning"
            ]
        )
        self.assertEqual(
            [
                f
                for f in lint.lint_text(
                    f"---\nname: s\ndescription: {words_60}\n---\n",
                    profile="skill",
                    path="s/SKILL.md",
                )
                if f.rule == "agent/description-length"
            ],
            [],
        )
        self.assertEqual(
            [
                f
                for f in lint.lint_text(
                    f"---\nname: s\ndescription: {words_61}\ndisable-model-invocation: true\n---\n",
                    profile="skill",
                    path="s/SKILL.md",
                )
                if f.rule == "agent/description-length"
            ],
            [],
        )

        for bad_desc in (
            "Generate plans. Use when starting a task.",
            "First sentence. Second sentence.",
        ):
            with self.subTest(bad_desc=bad_desc):
                self.assertTrue(
                    [
                        f
                        for f in lint.lint_text(
                            f"---\nname: s\ndescription: {bad_desc}\ndisable-model-invocation: true\n---\n",
                            profile="skill",
                            path="s/SKILL.md",
                        )
                        if f.rule == "agent/user-invoked-triggers" and f.severity == "warning"
                    ]
                )
        self.assertEqual(
            [
                f
                for f in lint.lint_text(
                    "---\nname: s\ndescription: Generate plans for small features.\ndisable-model-invocation: true\n---\n",
                    profile="skill",
                    path="s/SKILL.md",
                )
                if f.rule == "agent/user-invoked-triggers"
            ],
            [],
        )

    def test_agent_broken_link(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            skill_dir = Path(tmpdir) / "my-skill"
            skill_dir.mkdir()
            (skill_dir / "ref.md").write_text("# Ref\n", encoding="utf-8")
            skill_md = skill_dir / "SKILL.md"

            bad_text = (
                "---\nname: my-skill\ndescription: Link test.\n---\n\n"
                "Read [missing](missing.md) and ![pic](img/nope.png).\n"
            )
            bad_findings = [
                f
                for f in lint.lint_text(bad_text, profile="skill", path=str(skill_md))
                if f.rule == "agent/broken-link"
            ]
            self.assertEqual(len(bad_findings), 2)
            self.assertTrue(all(f.severity == "error" for f in bad_findings))

            good_text = (
                "---\nname: my-skill\ndescription: Link test.\n---\n\n"
                "Read [ok](<ref.md#top>), [anchor](#local), and [web](https://example.com/x).\n"
                "```md\n[ignored](missing.md)\n```\n"
            )
            self.assertEqual(
                [
                    f
                    for f in lint.lint_text(good_text, profile="skill", path=str(skill_md))
                    if f.rule == "agent/broken-link"
                ],
                [],
            )

    def test_agent_step_done_negation_noop_and_sprawl(self) -> None:
        # agent/step-done
        missing_done = (
            "---\nname: s\ndescription: Steps.\n---\n\n"
            "## Step 1: Gather facts\n\nRead the files.\n"
        )
        step_findings = [f for f in lint.lint_text(missing_done, profile="skill", path="s/SKILL.md") if f.rule == "agent/step-done"]
        self.assertEqual(len(step_findings), 1)
        self.assertEqual(step_findings[0].severity, "warning")

        custom_done = (
            "---\nname: s\ndescription: Steps.\n---\n\n"
            "## 1. Gather facts\n\nRead the files.\n\n### Substep\n\nReady when all files are read.\n"
        )
        self.assertEqual(
            [
                f
                for f in lint.lint_text(
                    custom_done,
                    profile="skill",
                    path="s/SKILL.md",
                    config=lint.Config(done_marker="Ready when"),
                )
                if f.rule == "agent/step-done"
            ],
            [],
        )

        # agent/negation-density (> 1 in 10 sentences)
        dense_neg = (
            "---\nname: s\ndescription: Negs.\n---\n\n"
            "Do not edit config.\nNever skip tests.\nRun the suite.\nCheck output.\nSave report.\n"
        )
        neg_findings = [
            f for f in lint.lint_text(dense_neg, profile="skill", path="s/SKILL.md") if f.rule == "agent/negation-density"
        ]
        self.assertEqual(len(neg_findings), 1)
        self.assertEqual((neg_findings[0].line, neg_findings[0].col, neg_findings[0].severity), (1, 1, "warning"))
        self.assertIn("6", neg_findings[0].message)
        self.assertIn("7", neg_findings[0].message)

        safe_neg = (
            "---\nname: s\ndescription: Safe.\n---\n\n"
            "Do not edit config.\n"
            + "\n".join(f"Step {i} runs cleanly." for i in range(2, 11))
            + "\n"
        )
        self.assertEqual(
            [f for f in lint.lint_text(safe_neg, profile="skill", path="s/SKILL.md") if f.rule == "agent/negation-density"],
            [],
        )

        # agent/no-op
        noop_text = "Be careful and remember to check output carefully."
        noop_findings = [f for f in lint.lint_text(noop_text, profile="skill", path="s/guide.md") if f.rule == "agent/no-op"]
        self.assertGreaterEqual(len(noop_findings), 3)
        self.assertTrue(all(f.severity == "warning" for f in noop_findings))
        self.assertEqual(
            [f for f in lint.lint_text("Check every modified file.", profile="skill", path="s/guide.md") if f.rule == "agent/no-op"],
            [],
        )

        # agent/sprawl (> 500 lines)
        sprawl_lines = "---\nname: s\ndescription: Big.\n---\n\n" + "\n".join(f"Line {i}." for i in range(1, 502))
        sprawl_findings = [f for f in lint.lint_text(sprawl_lines, profile="skill", path="s/SKILL.md") if f.rule == "agent/sprawl"]
        self.assertEqual(len(sprawl_findings), 1)
        self.assertEqual((sprawl_findings[0].line, sprawl_findings[0].col, sprawl_findings[0].severity), (1, 1, "warning"))

        ok_size = "---\nname: s\ndescription: Small.\n---\n\nLine 1.\n"
        self.assertEqual(
            [f for f in lint.lint_text(ok_size, profile="skill", path="s/SKILL.md") if f.rule == "agent/sprawl"],
            [],
        )


class TestAgentFolderRules(unittest.TestCase):
    def test_duplicate_and_orphan_file_folder_rules(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            skill_dir = Path(tmpdir) / "demo-skill"
            scripts_dir = skill_dir / "scripts"
            refs_dir = skill_dir / "references"
            pycache_dir = scripts_dir / "__pycache__"
            pycache_dir.mkdir(parents=True)
            refs_dir.mkdir(parents=True)

            (scripts_dir / "helper.py").write_text("print('ok')\n", encoding="utf-8")
            (scripts_dir / "unused.py").write_text("print('unused')\n", encoding="utf-8")
            (pycache_dir / "helper.cpython-312.pyc").write_bytes(b"pyc")
            (skill_dir / ".bow-lint.json").write_text("{}", encoding="utf-8")
            (skill_dir / ".hidden-note.md").write_text("Hidden.\n", encoding="utf-8")

            repeated = "Validate every configuration file before starting the local server process."
            short_repeat = "Run the fast build script first."
            (refs_dir / "extra.md").write_text(
                f"# Extra\n\n{repeated}\n\n{short_repeat}\n",
                encoding="utf-8",
            )
            (skill_dir / "SKILL.md").write_text(
                "---\n"
                "name: demo-skill\n"
                "description: Demo skill for folder rules.\n"
                "---\n\n"
                "# Demo skill\n\n"
                f"{short_repeat}\n\n"
                f"{repeated}\n\n"
                "Run `scripts/helper.py` and read [extra](references/extra.md).\n",
                encoding="utf-8",
            )

            res = run_cli("--format", "json", str(skill_dir))
            self.assertEqual(res.returncode, 0, res.stderr)
            findings = json.loads(res.stdout)
            dup_findings = [f for f in findings if f["rule"] == "agent/duplicate"]
            orphan_findings = [f for f in findings if f["rule"] == "agent/orphan-file"]

            self.assertEqual(len(dup_findings), 1, f"Expected 1 duplicate finding: {findings!r}")
            self.assertEqual(dup_findings[0]["severity"], "warning")
            self.assertTrue(dup_findings[0]["path"].endswith("extra.md"))
            self.assertIn("SKILL.md:10", dup_findings[0]["message"])

            self.assertEqual(len(orphan_findings), 1, f"Expected 1 orphan finding: {findings!r}")
            self.assertEqual(orphan_findings[0]["severity"], "warning")
            self.assertEqual((orphan_findings[0]["line"], orphan_findings[0]["col"]), (1, 1))
            self.assertIn("unused.py", orphan_findings[0]["message"])
            self.assertNotIn("helper.py", orphan_findings[0]["message"])

            # Removing unused.py leaves 0 orphan findings.
            (scripts_dir / "unused.py").unlink()
            res_clean_orphan = run_cli("--format", "json", str(skill_dir / "SKILL.md"))
            self.assertEqual(res_clean_orphan.returncode, 0, res_clean_orphan.stderr)
            findings_clean = json.loads(res_clean_orphan.stdout)
            self.assertEqual([f for f in findings_clean if f["rule"] == "agent/orphan-file"], [])

    def test_doc_and_chat_profiles_run_no_agent_rules(self) -> None:
        agent_heavy = (
            "## Step 1: Start\n\n"
            "Be careful and make sure to do this carefully.\n"
            "Do not stop.\nNever skip.\n"
        )
        for profile in ("doc", "chat"):
            with self.subTest(profile=profile):
                findings = lint.lint_text(agent_heavy, profile=profile, path="guide.md")
                self.assertEqual([f for f in findings if f.rule.startswith("agent/")], [])


class TestPhase4Integration(unittest.TestCase):
    def test_bow_communication_folder_lints_cleanly_and_docs_updated(self) -> None:
        res = run_cli("bow-communication/")
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)

        skill_text = (REPO_ROOT / "bow-communication" / "SKILL.md").read_text(encoding="utf-8")
        self.assertNotIn("find these patterns", skill_text.lower())

    def test_all_repo_skills_clean_and_policy_compliant(self) -> None:
        skill_dirs = ("bow-communication", "bow-feature-plan", "bow-icons")
        res = run_cli("--format", "json", *skill_dirs)
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        findings = json.loads(res.stdout)
        errors = [f for f in findings if f["severity"] == "error"]
        self.assertEqual(errors, [], f"Expected 0 errors across skill files: {errors!r}")

        skill_files = [
            p
            for d in skill_dirs
            for p in sorted((REPO_ROOT / d).rglob("*.md"))
        ]
        self.assertEqual(len(skill_files), 7, f"Unexpected skill file set: {skill_files!r}")

        for skill_file in skill_files:
            rel = skill_file.relative_to(REPO_ROOT).as_posix()
            with self.subTest(file=rel):
                text = skill_file.read_text(encoding="utf-8")
                doc = lint._build_document(text, path=rel)
                sup = doc.suppressions
                self.assertEqual(
                    sup.file_disabled,
                    set(),
                    f"File-wide suppression not allowed in {rel}: {sup.file_disabled!r}",
                )
                inline_count = len(sup.line_disabled) + len(sup.range_disabled)
                self.assertLessEqual(
                    inline_count,
                    2,
                    f"Too many inline suppressions ({inline_count}) in {rel}",
                )

        comm_text = (REPO_ROOT / "bow-communication" / "SKILL.md").read_text(encoding="utf-8").lower()
        self.assertIn("100% of errors", comm_text)
        self.assertIn("heuristic-based", comm_text)
        self.assertIn("optional to fix", comm_text)


if __name__ == "__main__":
    unittest.main()
