# Personal skill directory

[![skills.sh](https://skills.sh/b/bowuigi/skills)](https://skills.sh/bowuigi/skills)

They're here in case other people find them useful. Also so I can share them on work teams.

Every skill here is prefixed with `bow-` both for searchability and to avoid conflicts with other skill packs.

_Note:_ Some of the skills contain harness-specific information (e.g. experiment directories). I use OpenCode and Pi, so those are prioritized.

# Installation

Run `npx skills add https://github.com/Bowuigi/Skills` and pick whichever you want.

Usage notes:

- `bow-feature-plan` depends on `bow-communication`
- `bow-communication` depends on `mattpocock/skills@writing-for-agents` and `aminblg/simpleenglish`, but produces reasonable results even without them
- Use `bow-communication` instead of `grilling` / `grill-me` to improve planning experience (specially on non-huge LLMs)

Credits:

- `bow-testing` is a refined combination of `dubzzz/fast-check@javascript-testing-expert` and the testing part of `mattpocock/skills@tdd`
- `bow-communication`'s linter also checks for many issues listed in `mattpocock/skills@writing-for-agents` and `aminblg/simpleenglish`
