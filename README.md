# Personal skill directory

[![skills.sh](https://skills.sh/b/bowuigi/skills)](https://skills.sh/bowuigi/skills)

They're here in case other people find them useful. Also so I can share them on work teams.

Every skill here is prefixed with `bow-` both for searchability and to avoid conflicts with other skill packs.

_Note:_ Some of the skills contain harness-specific information (e.g. experiment directories). I use OpenCode and Pi, so those are prioritized.

# Installation

Run `npx skills add https://github.com/Bowuigi/Skills` and pick whichever you want.

Usage notes:

- `bow-feature-plan` depends on `bow-communication`
- Use `bow-communication` instead of `grilling` / `grill-me` to improve planning experience (specially on non-huge LLMs)

## Linting

The shared linter in `bow-communication/scripts/lint.py` checks Markdown documents and messages against three rule packs:

- `com` (`bow-communication`): message style, flattery, fake empathy, em dashes, and question rounds.
- `ste` (`simple-english`): Simplified Technical English grammar, sentence length, word swaps, and spelling.
- `agent` (`writing-for-agents`): skill frontmatter, relative links, step completion markers, negation density, no-ops, duplicate sentences, and orphan files.

Lint a single file (the linter picks the profile automatically):

```sh
python3 bow-communication/scripts/lint.py path/to/file.md
```

Lint a skill folder (this also checks for duplicate sentences and orphan files):

```sh
python3 bow-communication/scripts/lint.py bow-communication/
```

Run the linter test suite:

```sh
python3 -m unittest discover -s tests -v
```

Place an optional `.bow-lint.json` file in a folder to configure `disable`, `synonymGroups`, `doneMarker`, and `strict`.
