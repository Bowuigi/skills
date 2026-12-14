# Component testing

Consult this reference when writing or reviewing UI component tests, DOM interaction tests, snapshots, or visual screenshot tests.

## Keep component tests thin

- Extract complex state transitions, formatting, and validation logic from components into pure TypeScript functions, and test those functions directly.
- Skip tests for trivial pass-through components with no branching, state, or interaction logic.

## Test user-visible behavior

- Query elements by accessible roles, labels, and visible text (`getByRole`, `getByLabelText`, `getByText`).
- Reserve `getByTestId` for elements with no accessible role or visible text.
- Drive interactions the way a user does (clicking, typing, keyboard focus) and assert visible DOM changes or emitted callbacks rather than internal component state.
- When running in a headless DOM (Testing Library), focus on DOM structure, accessibility attributes, and user interactions.
- When running in browser mode (for instance `@vitest/browser-playwright`), test real layout, styling, and user interactions.

## Snapshots and screenshots

- When browser testing is available, use screenshot tests for visual regressions on design-system or layout-critical components.
- When browser screenshot tests are unavailable, fall back to DOM structure snapshots.
- Keep snapshots small and intentional so a reviewer can tell which structural contract the snapshot protects.
- Prefer explicit assertions over large snapshots that capture unrelated markup.
