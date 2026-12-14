---
name: bow-feature-plan
description: Plan a small feature as ordered ATDD phases for executor agents.
disable-model-invocation: true
---

# bow-feature-plan

Plan a small feature: one that fits in one planning session but needs more than one session to implement. The result is a plan file that executor agents follow one phase at a time.

Load the `bow-communication` skill first. Use it for every question, summary, and document in this skill.

## Experiments

When running code settles a question faster than asking the user, run an experiment. Use the harness's scratch directory:

- OpenCode: `/tmp/opencode/`
- Pi: `/tmp/pi-experiments/`
- Other harnesses: the harness's scratch directory, or a new directory from `mktemp -d`.

If an experiment needs the project (its dependencies or its build), run it in the project folder. Delete it as soon as you have the result.

## Step 1: Interview

Interview the user about the feature in question rounds (see `bow-communication`).

- Read the project files you need to ask good questions. Use only the local repository and its docs. Use external sources (issue trackers, the web) only when the user asks.
- When the user marks the feature as **exploratory**, they have only a rough idea. Help them shape it into a full concept. Contradictions are likely: ask about each one.

Done when you can say what the feature is (and why it is needed, if that matters), and every decision has an explicit answer from the user.

## Step 2: Confirmation

Send the confirmation summary (see `bow-communication`). Include a proposed plan file path. The user decides the path:

- If the user already named a path, use it.
- If not, follow the project's conventions (for example an existing `plans/`, `docs/plans/`, or `specs/` folder).
- If the project has no convention, suggest `plans/<feature-slug>.md`.

End with "Confirm to start writing the plan."

Done when the user confirms the summary and the plan path.

## Step 3: Plan writing

Write the plan to the confirmed path. It has four sections, in this order:

- **Final goal**: what to implement, and why if the user said why. It guides every phase.
- **Relevant context**: files, docs, and facts that an executor agent needs. Good context means fewer user interruptions.
- **Methodology**: numbered steps for executor agents. Include:
  - Work in ATDD style. For each phase, write the acceptance tests first, then do the work, then run the tests. Repeat until every criterion passes.
  - Complete one phase per session. Treat earlier phases as complete. The user reviews and commits each phase.
  - Run experiments as the Experiments section above says. Copy the directory list into the plan.
- **Plan phases**: phases that each fit in one session, in order. The heading of each phase is `Phase <n>: <title>`, so it is easy to search for. Each phase has three subsections:
  - **Goal of phase `<n>`**: what this phase achieves, and nothing past it. Executor agents that read a goal which mentions later work often implement later phases proactively (bad).
  - **Description of phase `<n>`**: short declarative paragraphs about what to implement. Describe behaviour and interfaces, not full code listings.
  - **Acceptance criteria of phase `<n>`**: short declarative specifications. Tag each criterion with one of these:
    - _agent-tested_: the executor checks it with an experiment. This is flexible, but it runs only once.
    - _code-tested_: the executor adds a test to the codebase. The test can run again later, and it shows the reviewer how the agent understood correct behaviour.

The user usually starts each phase with "Implement phase `<n>` of `<plan file>`". Write the plan so that this prompt is enough.

Done when the plan file exists, it has the four sections, every phase has its three subsections, and every criterion has a tag.
