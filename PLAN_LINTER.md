# Plan: a shared linter for `bow-communication`

## Final goal

Add one generic linter to the `bow-communication` skill. The linter checks the lintable rules of three skills:

- `bow-communication`: message style and question rounds.
- `simple-english`: the searchable and countable checks of ASD-STE100.
- `writing-for-agents`: skill structure, pointers, and known no-ops.

Why: `simple-english` tells each agent to "search the draft for each pattern". Each agent then writes its own greps, so results differ between agents and harnesses. One shared linter gives every agent the same checks and the same result.

The linter is for written documents first: plans, READMEs, skills, `AGENTS.md`. Chat messages are linted only when they carry a question round, a confirmation summary, or more than 10 lines.

## Relevant context

Repository: `/home/bowuigi/projects/Skills/skills` (a skill hub; every skill has the `bow-` prefix).

Files in this repository:

- `bow-communication/SKILL.md`: the skill that gets the linter. Read it first. The linter replaces its "find these patterns and rewrite them" list.
- `bow-feature-plan/SKILL.md`, `bow-icons/`, `README.md`: existing content. They contain known lint hits (for example the British spelling "behaviour"). **Leave the existing text unchanged.** The user will fix these hits later as a separate test of the linter.

Rule sources outside the repository (read them; copy word lists from them, do not invent lists):

- `/home/bowuigi/.agents/skills/simple-english/SKILL.md`: STE rule catalog, modal ladder, recurring errors, consistency pass. Rule numbers in lint messages must exist in this file.
- `/home/bowuigi/.agents/skills/simple-english/references/checklist.md`: the "Mechanical checks (searchable)" table. Every row maps to a rule in this plan.
- `/home/bowuigi/.agents/skills/simple-english/references/word-swaps.md`: the slop-to-simple table. Source for `ste/filler` and `ste/word-swap`.
- `/home/bowuigi/.agents/skills/writing-for-agents/SKILL.md` and `SKILL-MECHANICS.md`: source for the `agent` pack.

If one of these files is missing, stop and ask the user.

Decisions already made with the user:

- Engine: one Python 3 file, standard library only. Assume Python 3 is always available. No fallback text for a missing Python.
- Location: `bow-communication/scripts/lint.py`. Tests go in `tests/` at the repository root, so they are not copied when people install the skill.
- No nested-list rule. STE rule 4.3 bans nested lists, but `bow-communication` uses them on purpose. Do not implement that part of 4.3.
- Severity: **errors** come from exact rules and block "done". **Warnings** come from heuristics: the agent reviews each one, then fixes it or suppresses it with a reason.

## Methodology

Executor agents: follow these steps for the one phase that you were asked to do.

1. Treat all earlier phases as completed and committed. Do only the phase you were asked to do. Leave later phases to later sessions.
2. Work in ATDD style:
   1. Write the _code-tested_ acceptance criteria of the phase as tests in `tests/test_lint.py` first. Run them and see them fail.
   2. Implement the phase.
   3. Run the tests: `python3 -m unittest discover -s tests -v`.
   4. Do the _agent-tested_ criteria as experiments.
   5. Repeat until every criterion of the phase passes.
3. Run experiments in the scratch directory of your harness:
   - OpenCode: `/tmp/opencode/`
   - Pi: `/tmp/pi-experiments/`
   - Other harnesses: the scratch directory of the harness, or a new directory from `mktemp -d`.

   If an experiment needs the repository, run it in the repository and delete it when you have the result.
4. Keep `lint.py` free of third-party imports. `python3 -I -S bow-communication/scripts/lint.py --list-rules` must run.
5. Stop at the end of the phase. The user reviews every change and commits.

## Shared design (reference for all phases)

### Profiles

Each profile adds rule packs to the one before it.

| Profile | Packs | Picked automatically for |
| --- | --- | --- |
| `chat` | `com` | stdin (`-`) |
| `doc` | `com` + `ste` | Any other `.md` file |
| `skill` | `com` + `ste` + `agent` | `SKILL.md`, `AGENTS.md`, `CLAUDE.md`, and `.md` files inside a folder that has a `SKILL.md` |

`--profile` overrides the automatic choice.

### Markdown masking

Masking keeps line and column positions. It replaces each untouchable span with one placeholder character, padded with spaces to the same length. The placeholder counts as one word (STE rules 8.5 and 8.6), and no pattern rule can match inside the span.

- Frontmatter, fenced code, and indented code: hidden from the `com` and `ste` packs. The `agent` pack reads the frontmatter.
- Inline code, URLs, and link targets. Link text stays visible.
- Double-quoted text, and text in parentheses: masked for word counts only.
- HTML comments, except suppression comments.

### Sentences

- The splitter cuts on `.`, `!`, or `?` that is followed by a space and an uppercase letter, or by the end of the block.
- An abbreviation guard keeps `e.g.`, `i.e.`, `etc.`, `vs.`, and initials from ending a sentence.
- A lead-in colon before a list ends a sentence, and each list item starts a new sentence (STE 8.4).
- Headings and table cells get no sentence-length or paragraph rules.

### Data model and CLI

```python
@dataclass
class Finding:
    path: str
    line: int
    col: int
    severity: str          # "error" | "warning"
    rule: str              # "ste/modal"
    message: str           # "Banned modal 'should' (STE 3.2)."
    fix: str | None        # "Use 'must' for a requirement, or state it as fact."

@dataclass
class Rule:
    id: str
    severity: str
    packs: set[str]
    source: str            # "STE 3.2", "writing-for-agents: Negation", ...
    doc: str
    check: Callable[["Document", "Config"], Iterable[Finding]]

def lint_text(text: str, profile: str, path: str = "-", config: Config | None = None) -> list[Finding]: ...
```

```text
python3 lint.py [PATHS... | -] [--profile chat|doc|skill] [--strict]
                [--format text|json] [--config FILE] [--list-rules]
```

- A folder argument lints each `.md` file in it. For a folder with a `SKILL.md`, it also runs the folder-level `agent` rules.
- Exit codes: `0` means no errors, `1` means at least one error, `2` means a usage error. Warnings do not change the exit code.
- `--list-rules` prints the ID, severity, packs, source, and description of each rule.

Text output: one finding per line, then a summary line.

```text
bow-feature-plan/SKILL.md:52:9: error ste/spelling: 'behaviour' is British spelling (STE 1.14). Fix: 'behavior'.
my-skill/SKILL.md:31:1: warning agent/step-done: Section 'Step 1: Interview' has no 'Done when' line.
2 files, 1 error, 1 warning.
```

### Suppression and config

Suppression comments (Markdown files only):

```markdown
<!-- bow-lint-disable-next-line ste/modal: quoting the banned word -->
<!-- bow-lint-disable-file agent/negation-density: guardrail list, kept on purpose -->
```

A suppression comment without a `: reason` part gives the warning `lint/suppress-reason`.

### Rule table

`E` is an error and `W` is a warning. STE rule numbers are the ones in `simple-english/SKILL.md`.

**Pack `com`** (`bow-communication`), main ones:

| ID | Sev | Finds | Source |
| --- | --- | --- | --- |
| `com/em-dash` | E | `—` outside code | Every message |
| `com/flattery` | E | "You're absolutely right", "Great question", "Excellent point", "I hope this helps", and similar flattery or sycophancy | Every message |
| `com/fake-empathy` | E | "I'm terribly sorry", "sorry you feel", "sincerely apologize", "sorry for any inconvenience", "I understand how frustrating", and similar fake empathy | Every message |
| `com/not-x-its-y` | W | `(it's\|it is\|this is\|that's) not ... , (it's\|it is\|but)` and `not just ... but` | Every message |
| `com/closing-recap` | W | The last paragraph starts with "In summary", "To summarize", "In short", "Overall", or "To recap" | Every message |
| `com/long-list-item` | W | A list item of more than 25 words | Every message |
| `com/round-size` | E | More than 4 `❓` questions in one input | Asking questions |
| `com/round-recommendation` | E | A `❓` question with no `➡️` line before the next `❓` or the end | Asking questions |

**Pack `ste`** (`simple-english`, pragmatic mode by default):

| ID | Sev | Finds | Source |
| --- | --- | --- | --- |
| `ste/contraction` | E | `'ll`, `'re`, `'ve`, `n't`, `it's`, and `'s` after a pronoun | 4.2 |
| `ste/perfect-tense` | E | `has been`, `have been`, `had been` | 3.4 |
| `ste/perfect-tense-guess` | W | `has` or `have` + a word that ends in `-ed` | 3.4 |
| `ste/modal` | E | should, would, may, might, could, shall | 3.2, modal ladder |
| `ste/progressive-passive` | E | `is being`, `are being`, `was being`, `were being` | 3.4, 3.5 |
| `ste/ing-clause` | E | `, making`, `, allowing`, `, enabling`, `, ensuring` | 3.5 |
| `ste/ing-clause-guess` | W | Any other `, <word>ing` | 3.5 |
| `ste/semicolon` | E | `;` | 8.1 |
| `ste/latin-abbr` | E | `e.g.`, `i.e.`, `etc.` | GR-6 |
| `ste/filler` | E | The "(delete)" rows of `word-swaps.md` (simply, just, easily, robust, and more) | Checklist, word swaps |
| `ste/word-swap` | E | The other rows of `word-swaps.md`, and the recurring-error table of `SKILL.md`. The message gives the replacement. | Word swaps, recurring errors |
| `ste/above-below` | E | `the (example\|section\|table\|list\|step) (above\|below)` | Recurring errors |
| `ste/complete-adj` | E | `is complete`, `are complete` | Recurring errors |
| `ste/trailing-condition` | W | ` if ` or ` when ` in the middle of a sentence | 5.4 |
| `ste/sentence-length` | E/W | More than 25 words is an error. More than 20 words in a numbered list item is a warning (procedural limit, guessed from the numbering). | 5.1, 6.3, 8.4 to 8.7 |
| `ste/paragraph-length` | E | More than 6 sentences in a paragraph | 6.6 |
| `ste/list-item-case` | E | A list item that starts with a lowercase letter. A start on a placeholder is permitted. | 4.3 |
| `ste/list-item-punct` | E | A list item that ends with `,` or `;` | 4.3 |
| `ste/list-lead-in` | W | A list whose lead-in paragraph does not end with `:` | 4.3 |
| `ste/synonym-rotation` | E | Two or more members of one group in one file: {check, verify, confirm, ensure}, {config, configuration, settings, options}, {run, execute}, {delete, drop, destroy}, plus `synonymGroups` from the config | 1.11, 9.4 |
| `ste/spelling` | E | A list of about 60 British spellings (behaviour, colour, organise, analyse, centre, licence, and more) | 1.14 |
| `ste/phrasal-verb` | W | A list: set up, go down, find out, carry out, look into, figure out, and more | 9.3 |
| `ste/passive-guess` | W | A form of `be` + a word that ends in `-ed`, or a common irregular past participle | 3.6 |
| `ste/strict-verb` | E | `--strict` or `"strict": true` only: check, verify, confirm, ensure, execute, display, render, and the other rejected verbs of the dictionary-rulings table. The message gives the strict replacement. | Dictionary rulings |

**Pack `agent`** (`writing-for-agents`):

| ID | Sev | Finds | Source |
| --- | --- | --- | --- |
| `agent/frontmatter` | E | A `SKILL.md` with no frontmatter, no `name`, or no `description`. A `name` that is not `[a-z0-9-]+` or that does not match its folder. | Skill mechanics |
| `agent/description-limit` | E | A description of more than 1024 characters | Skill spec |
| `agent/broken-link` | E | A relative Markdown link to a file that does not exist | Context pointers |
| `agent/user-invoked-triggers` | W | `disable-model-invocation: true` together with a description that has "Use when" or more than one sentence | Skill mechanics |
| `agent/description-length` | W | A model-invoked description of more than 60 words | The two loads |
| `agent/step-done` | W | A heading that looks like a step (`Step N`, `N.`) with no `doneMarker` in its section | Completion criteria |
| `agent/negation-density` | W | One file-level warning when more than 1 in 10 sentences is a prohibition (do not, don't, never, avoid). The message lists the lines. | Negation |
| `agent/no-op` | W | "be thorough", "be careful", "make sure to", "it is important to", "remember to", "carefully" | No-ops |
| `agent/duplicate` | W | The same normalized sentence of 8 or more words twice in one skill folder | Single source of truth |
| `agent/orphan-file` | W | A file in the skill folder that `SKILL.md` never names | Context pointers |
| `agent/sprawl` | W | A `SKILL.md` of more than 500 lines or 5000 words | Sprawl |

## Plan phases

### Phase 1: Linter core and the `com` pack

#### Goal of phase 1

Build the linter engine and the `com` rule pack, so that `lint.py` can lint files and stdin with the `chat` profile.

#### Description of phase 1

Create `bow-communication/scripts/lint.py` with the data model, the CLI, the profiles, Markdown masking, the sentence splitter and STE word counter, suppression comments, the config file, and the text and JSON output. All of these are in "Shared design".

The engine registers rules from a `RULES` list. In this phase the list holds only the `com` pack and `lint/suppress-reason`. The `doc` and `skill` profiles already exist and are picked automatically, but they run only the rules that exist so far.

Create `tests/test_lint.py` with `unittest`. The tests call `lint_text` directly. The CLI tests run the script with `subprocess`.

#### Acceptance criteria of phase 1

Code-tested:

- Each `com` rule has at least one input that triggers it and one similar input that does not.
- A banned pattern inside fenced code, inline code, a URL, a link target, or frontmatter gives no finding.
- The reported column of a finding after a masked span is the column in the original text.
- The word counter counts each of these as one word: a backticked command, a parenthetical, a quoted string, a number with a unit, a hyphenated word.
- The splitter does not end a sentence at `e.g.`. A lead-in colon ends a sentence, and each list item is a new sentence.
- `disable-next-line` and `disable`/`enable` suppress only the named rule. A comment without a reason gives `lint/suppress-reason`.
- The automatic profile is `chat` for stdin, `skill` for `SKILL.md` and for `.md` files beside a `SKILL.md`, and `doc` for other `.md` files.
- A `.bow-lint.json` in a parent folder applies. `disable` removes a rule.
- The exit code is 0 with no errors, 1 with an error, and 2 for an unknown option. Warnings alone give 0.
- `--format json` prints valid JSON that holds every field of `Finding`.

Agent-tested:

- `python3 -I -S bow-communication/scripts/lint.py --list-rules` runs and lists every rule of this phase.
- `printf 'Great question — it is fine.\n' | python3 bow-communication/scripts/lint.py -` reports `com/flattery` and `com/em-dash` and exits with 1.

### Phase 2: The `ste` pack

#### Goal of phase 2

Add the `ste` rule pack, so that the `doc` and `skill` profiles check the lintable rules of `simple-english`.

#### Description of phase 2

Add each `ste` rule in the rule table to `RULES`. Copy word lists from the files in "Relevant context". Keep each list as a module-level constant beside its rule. Each message cites the STE rule number from the table and gives the fix when one exists.

`ste/strict-verb` runs only in strict mode. `ste/synonym-rotation` reports once per group per file, at the second distinct member, and names the first member and its line.

#### Acceptance criteria of phase 2

Code-tested:

- Each `ste` rule has at least one input that triggers it and one similar input that does not.
- Each row of the "Mechanical checks (searchable)" table in `checklist.md` has a test that triggers the matching rule.
- `ste/sentence-length` reports a 26-word descriptive sentence as an error and a 21-word numbered list item as a warning. A 25-word sentence with a long backticked command gives no finding.
- `ste/strict-verb` gives no finding without `--strict` and an error with it.
- `ste/synonym-rotation` reads `synonymGroups` from the config.
- The `chat` profile runs no `ste` rule.

Agent-tested:

- Lint `/home/bowuigi/.agents/skills/simple-english/SKILL.md` with `--profile doc`. Read 10 findings at random. Each is a real violation, or a known heuristic limit of a warning rule. Write any false positive of an error rule as a new failing test, then fix it.

### Phase 3: The `agent` pack

#### Goal of phase 3

Add the `agent` rule pack, so that the `skill` profile checks the structure rules of `writing-for-agents`.

#### Description of phase 3

Add each `agent` rule in the rule table to `RULES`. Frontmatter rules parse the YAML subset that skill files use (`key: value`, quoted strings, `|` blocks, `true`/`false`) without a YAML library.

The folder-level rules (`agent/duplicate`, `agent/orphan-file`) run once per skill folder when the input is a folder or a `SKILL.md`. `agent/orphan-file` counts a file as named when `SKILL.md` has its relative path or its file name. `agent/step-done` reads `doneMarker` from the config.

#### Acceptance criteria of phase 3

Code-tested:

- Each `agent` rule has at least one input that triggers it and one similar input that does not. Folder-level rules use temporary folders.
- `agent/frontmatter` accepts the frontmatter of `bow-communication/SKILL.md` and `bow-feature-plan/SKILL.md`.
- `agent/user-invoked-triggers` gives no finding for `bow-feature-plan/SKILL.md`.
- The `doc` profile runs no `agent` rule.

Agent-tested:

- `python3 bow-communication/scripts/lint.py .` runs on the whole repository without a crash and reports findings in `bow-feature-plan`, `bow-icons`, and `README.md`. Leave those findings unfixed. The user fixes them later as a separate test.

### Phase 4: Wire the linter into `bow-communication`

#### Goal of phase 4

Make `bow-communication` tell agents when and how to run the linter, and document the linter in the README.

#### Description of phase 4

Edit `bow-communication/SKILL.md` as this diff shows:

````diff
 ## Every message
 ...
 - Do what the prompt says. Ask only about real gaps in it.
+- If you messed up, acknowledge it in a short sentence and either plan to fix it (if possible) or analyze impact (if unfixable).

-Before you send, find these patterns and rewrite them:
-
-- Em dashes used as general punctuation.
-- "It's not X, it's Y" contrasts.
-- Flattery or automatic agreement ("You're absolutely right!", "Great question!").
-- Sycophancy.
-- Fake empathy ("I'm terribly sorry you feel this way"). If you messed up, acknowledge it in a short sentence and either plan to fix it (if possible) or analyze impact (if unfixable).
-- A closing recap of the same message.
-
-Done when the message has none of these patterns.
+If a message has a question round, a confirmation summary, or more than 10 lines, lint it before you send it. Pipe the draft into the linter in this skill's folder:
+
+```sh
+python3 <this skill's folder>/scripts/lint.py -
+```
+
+Done when the linter reports no errors and you have read every warning.
 ...
 ## Writing documents

 - For a document that people read (a plan, README, guide, documentation, or a report), load the `simple-english` skill.
 - For a document that agents read (a plan for executor agents, a skill, `AGENTS.md`), also load the `writing-for-agents` skill.
+- When the document is written, lint it: `python3 <this skill's folder>/scripts/lint.py <file>`. The linter picks the profile from the file. Add `--strict` when the user asks for STE compliance.
+- Fix each error. Fix each warning, or suppress it with `<!-- bow-lint-disable-next-line <rule>: <reason> -->` when the text is correct.

-Done when the document follows each skill you loaded.
+Done when the linter reports no errors, every warning is fixed or suppressed with a reason, and the document follows the judgment rules of each skill you loaded.
````

Add a "Linting" section to the end of `README.md`. It covers:

- What the linter checks (the three packs).
- The command for one file, and the command for a whole skill folder.
- The test command.
- The `.bow-lint.json` config file.

Leave the rest of `README.md` unchanged.

Then lint `bow-communication/`. If the linter reports errors in `bow-communication/SKILL.md`, fix that text, because this phase edits that file anyway. Suppress a warning only with a reason.

#### Acceptance criteria of phase 4

Code-tested:

- A test lints `bow-communication/` (the folder) and gets exit code 0.

Agent-tested:

- `bow-communication/SKILL.md` matches the diff, and the "find these patterns" list is gone.
- The new "Linting" section of `README.md` gives no error when you lint it alone (copy it to the scratch directory and lint the copy). Errors in older parts of `README.md` stay.
- `git diff --stat` shows changes only in `bow-communication/`, `tests/`, and `README.md`. `bow-feature-plan/` and `bow-icons/` have no changes.
