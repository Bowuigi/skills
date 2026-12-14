---
name: bow-testing
description: Write, review, and fix TypeScript tests (unit, integration, and component; no black-box E2E). Use when adding tests, reviewing test quality, fixing flaky or coupled tests, mocking boundaries, or writing property-based tests. Defaults to Vitest and adapts to the installed runner.
---

# TypeScript testing

Tests verify observable behavior through public interfaces. They catch regressions, expose edge cases, and document how callers use the code. This skill covers unit, integration, and component tests in TypeScript. It excludes black-box end-to-end tests.

This skill covers TypeScript and Vitest by default. If the repository uses another runner or assertion library, adapt to the installed tools. Recommend optional packages (`fast-check`, `@fast-check/vitest`, Testing Library, `msw`) only when the task needs them.

## Steps

Follow the steps in order. Each step ends with a condition that tells you the step is done.

### 1. Find the seam

A seam is the public boundary where you observe behavior without reaching into internals. Pick the seam under test: a function, a module API, an HTTP handler, or a component contract.

If the repository has a `GLOSSARY.md` or domain doc, read it first. Match test names and inputs to the domain vocabulary of the codebase.

Done when every behavior to test maps to a named public seam.

### 2. Lay out the test file

Follow these layout rules:

- Mimic the existing test layout of the repository first.
- If no layout exists, colocate `<name>.test.ts` beside the source file, with one test file per source file.
- Group tests in a `describe` block named after the unit under test.
- Put `it` blocks inside `describe`, and prefer `it` over `test`.
- Start each `it` title with `"should"` so it reads as a specification sentence about what the unit does.
- Order simple documenting examples before edge cases and property-based tests, with no divider comments.
- Place file-local helpers below all `describe` blocks under a `// Helpers` comment.

Done when the file path, `describe` blocks, `it` titles, and helper placement match the layout rules.

### 3. Write behavioral tests

Structure every test body with visual Arrange-Act-Assert separation:

- Separate setup, execution, and assertions with blank lines.
- Omit `// Arrange`, `// Act`, and `// Assert` comments, unless the project-local convention uses them.
- Assert one focused behavior per test through the public seam.
- Keep test code and helpers linear, with no branching or loops that hide intent.
- Factor shared setup into single-purpose helpers with explicit names instead of catch-all `prepare` functions.
- Use realistic values in documenting examples, and generate unused fields with `@fast-check/vitest` or a factory helper.

```ts
import { describe, expect, it } from 'vitest';

import { calculateTotal } from './cart.ts';

describe('calculateTotal', () => {
  it('should sum line item prices', () => {
    const items = [{ price: 10 }, { price: 5 }];

    const total = calculateTotal(items);

    expect(total).toBe(15);
  });
});
```

Done when every test exercises the public seam with blank-line separation and one focused assertion.

### 4. Eliminate anti-patterns

Inspect every test for three failure modes:

- **Implementation-coupled**: Mocking internal collaborators, calling private methods, asserting call counts, or checking state through a side channel (like querying storage directly). Tests survive internal refactors.
- **Tautological**: Recomputing the expected value with the same logic as the code under test. Take expected values from a literal, a worked example, or the specification.
- **Mock drift**: A boundary double returning or throwing values the real dependency never produces. Anchor doubles to recorded responses, dependency types, or contract tests.

For concrete good and bad examples, and for boundary-mocking design, read [references/doubles-and-examples.md](references/doubles-and-examples.md).

Done when every test passes against the public contract with independent expected values and boundary-only doubles.

### 5. Keep tests deterministic

Control every source of flakiness:

- Stub network calls with `msw` or an injected boundary client.
- Control the clock with `vi.setSystemTime` or `@fast-check/vitest` date generation.
- Control randomness with `@fast-check/vitest` (or `fast-check`) so failures print a reproducible seed.
- Pin locale-dependent or timezone-dependent inputs explicitly.
- Reset mocks, spies, and globals in `beforeEach`, unless the Vitest configuration sets `mockReset`, `unstubEnvs`, and `unstubGlobals`.

Done when multiple test runs produce identical results regardless of time, network, or environment.

### 6. Verify test sensitivity and design smell

If you remove or break the tested behavior, the new test must fail. A test that stays green against broken code adds false confidence.

If a unit requires more than 10 parameters or test doubles to exercise, warn the user. Hard-to-test code signals an interface that handles too many responsibilities and benefits from splitting.

Done when every new test proves sensitivity to the tested behavior and you flag oversized interfaces.

## Specialized branches

Read the matching reference file when a task enters one of these branches:

- Mocking boundaries, designing testable interfaces, or comparing good and bad test examples: read [references/doubles-and-examples.md](references/doubles-and-examples.md).
- Testing invariants ("always" or "never"), edge cases, unused fields, controlled dates, async race conditions, or `faker` integration: read [references/property-based.md](references/property-based.md).
- Testing UI components, DOM interactions, snapshots, or screenshots: read [references/components.md](references/components.md).
