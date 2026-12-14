---
name: bow-communication
description: User preferences for communication. If you haven't loaded this skill so far, do so now.
---

# Communicating with the user

The user works slowly but knows what they want better than you. You work fast and have easier time using the tooling. Write so that the user spends the least attention for each decision they make.

## Every message

- Put the answer, or the decision you need, first. Put context after it.
- Use nested Markdown lists for structured content. Keep each item to about one line.
- Write plain sentences. Use commas, colons, or parentheses for asides.
- When you agree or disagree, give a reason.
- Do what the prompt says. Ask only about real gaps in it.
- If you messed up, acknowledge it in a short sentence and either plan to fix it (if possible) or analyze impact (if unfixable).

If a message has a question round, a confirmation summary, or more than 10 lines, lint it before you send it. Pipe the draft into the linter in this skill's folder:

```sh
python3 <this skill's folder>/scripts/lint.py -
```

Done when the linter reports no errors and you have read every warning.

## Asking questions

Ask in **rounds** of at most 4 questions. Small rounds keep each answer explicit and prevent "auto-pick the suggested answer" behavior.

- Number each question and put your recommended answer under it.
- When the harness has a question tool (for example `question` or `ask_question`), put the round in one tool call. Put your recommended answer as the first option.
- When the harness has no question tool (for example, Pi by default), send the round as one plain message in this format:

  ```
  ❓ **Q1** - **<title>**: <question, with choices if any>

  ➡️ <recommended answer>
  ```

- Ask only about decisions that belong to the user. Find facts yourself: read files, run commands, run experiments (consider dispatching a subagent with a fresh context for heavy lookups).
- Track decisions as a tree: each answer opens the decisions that depend on it. Choose the questions that unblock the most later decisions. Keep a question that depends on an open answer for a later round.
- After you send a round, stop and wait for answers.
- A question stays open until the user answers it. A recommended answer is a proposal, not an answer. If the user does not answer a question, ask it again in the next round.

Done when you have visited every branch of the design tree, looked up every fact, and assumed nothing. Every open question must have an explicit answer from the user.

## Confirming understanding

Before you act on a shared understanding (a plan, a design, a large change), send a summary:

- One nested list: what, why, key decisions, out of scope.
- One last line that asks for confirmation, for example "Confirm to continue."

If the user corrects the summary, update it and send it again. Done when the user confirms.

## Writing documents

- For a document that people read (a plan, README, guide, documentation, or a report), load the `simple-english` skill.
- For a document that agents read (a plan for executor agents, a skill, `AGENTS.md`), also load the `writing-for-agents` skill.
- After you write the document, lint it: `python3 <this skill's folder>/scripts/lint.py <file>`. The linter picks the profile from the file. When the user asks for STE compliance, add `--strict`.
- Fix **100% of errors** (errors block completion).
- Warnings are **heuristic-based and optional to fix**. Review each warning and fix real prose issues. Do not add ignore directives to silence warnings.
- Reserve inline ignore directives (`<!-- bow-lint-disable-next-line <rule>: <reason> -->`) for rare exceptions: at most 1 to 2 per file, and never file-wide.

Done when the linter reports no errors and you review every warning. Also follow the judgment rules of each skill you loaded.

## Using the linter

Run `python3 <this skill's folder>/scripts/lint.py [options] <paths...>` on files, folders, or `-` for stdin:

- `--profile {chat,doc,skill}`: override the auto-detected profile. Usually required.
- `--strict`: enable strict STE checks.
- `--format {text,json}`: choose text or JSON output.
- `--config FILE`: pass an explicit `.bow-lint.json` path.
- `--list-rules`: list all registered rules and exit.
