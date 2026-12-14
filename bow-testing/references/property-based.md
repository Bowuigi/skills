# Property-based testing

Consult this reference when writing property-based tests, controlling random values or dates, testing async race conditions, or integrating `faker` with `fast-check`.

Property-based tests complement example-based tests. Use example-based tests for clear documentation and specific scenarios. Place property-based tests after them in the `describe` block to hunt edge cases and enforce invariants ("always" or "never").

## Prefer `@fast-check/vitest`

Use `@fast-check/vitest` syntax (`it` with `{ g }` and `it.prop`) whenever possible. Fall back to plain `fast-check` only when `@fast-check/vitest` is absent or another test runner is in use.

### Generating unused fields and controlled dates with `g`

Pass the arbitrary function and its parameters separately to `g`. Pass `g(fc.string)` and `g(fc.date, { noInvalidDate: true })`, rather than calling the arbitrary first.

```ts
import { describe, expect, vi } from 'vitest';
import { fc, it } from '@fast-check/vitest';

import { computeAge } from './age.ts';

describe('computeAge', () => {
  it('should return a positive age after the birthday', ({ g }) => {
    vi.setSystemTime(g(fc.date, { min: new Date('2010-02-04'), noInvalidDate: true }));
    const user = {
      name: g(fc.string),
      birthday: '2010-02-03',
    };

    const age = computeAge(user);

    expect(age).toBeGreaterThan(0);
  });
});
```

### Universal properties with `it.prop`

```ts
import { describe, expect } from 'vitest';
import { fc, it } from '@fast-check/vitest';

import { isSubstring } from './strings.ts';

describe('isSubstring', () => {
  it.prop([fc.string(), fc.string(), fc.string()])('should always find an embedded substring', (a, b, c) => {
    const text = a + b + c;

    const result = isSubstring(text, b);

    expect(result).toBe(true);
  });
});
```

## Fallback syntax with plain `fast-check`

When `@fast-check/vitest` is unavailable, wrap `fc.assert(...)` inside an `async` test callback and always `await` it, even for synchronous predicates.

In `fast-check` v5 and newer, `fc.property` handles both synchronous and asynchronous predicates. In `fast-check` v4, use `fc.property` for synchronous predicates and `fc.asyncProperty` for asynchronous predicates.

```ts
// Generator fallback (equivalent to `it('...', ({ g }) => { ... })`)
import { describe, expect, it } from 'vitest';
import * as fc from 'fast-check';

it('should compute a value', async () => {
  await fc.assert(
    fc.property(fc.gen(), (g) => {
      const value = g(fc.string);

      expect(value).toBeTypeOf('string');
    }),
  );
});

// Property fallback (equivalent to `it.prop([...arbitraries])('...', (...values) => { ... })`)
it('should satisfy an invariant', async () => {
  await fc.assert(
    fc.property(fc.string(), fc.string(), (a, b) => {
      expect((a + b).length).toBe(a.length + b.length);
    }),
  );
});
```

## Designing properties and arbitraries

- Construct inputs with known relationships instead of reimplementing the algorithm inside the test.
- Assert observable characteristics of the output when the exact output is unknown.
- Keep default arbitrary ranges and lengths unless the specification requires a bound.
- If large generated inputs slow execution, pass `size: '-1'` instead of adding an artificial `maxLength`.
- Prefer built-in arbitrary parameters and `.map()` over `.filter()` and `fc.pre()` because filtering slows generation. Use `fc.nat().map((n) => n * 2)` for even numbers.
- If multiplication or exponentiation risks number overflow, use `bigint` inside predicates.

### Classical property patterns

Use these five patterns to find properties that prevent tautologies:

1. **Input-independent invariants**: For every finite number `d`, `Math.floor(d)` is an integer.
2. **Input-derived relations**: `sorted(data)` contains the same elements as `data`.
3. **Restricted-input identities**: Deduplicating an array with unique items returns an equal array.
4. **Round-trip combinations**: `decompress(compress(data))` equals `data`.
5. **Simpler-oracle comparisons**: Binary search on a sorted array matches linear search.

## Async race conditions with `fc.scheduler()`

When a function accepts asynchronous callbacks, use `fc.scheduler()` to test every resolution order.

```ts
import { describe, expect, vi } from 'vitest';
import { fc, it } from '@fast-check/vitest';

import { queue } from './queue.ts';

describe('queue', () => {
  it.prop([fc.scheduler()])('should resolve results in call order', async (s) => {
    const seen: number[] = [];
    const call = vi.fn((value: number) => Promise.resolve(value));
    const queued = queue(s.scheduleFunction(call));

    await s.waitFor(
      Promise.all([
        queued(1).then((value) => seen.push(value)),
        queued(2).then((value) => seen.push(value)),
      ]),
    );

    expect(seen).toEqual([1, 2]);
  });
});
```

## Integrating `@faker-js/faker`

If a project uses `@faker-js/faker`, wire it through `fast-check` so generated fake data stays seeded and reproducible:

```ts
import { base, Faker, type Randomizer } from '@faker-js/faker';
import * as fc from 'fast-check';

class FakerArbitrary<TValue> extends fc.Arbitrary<TValue> {
  constructor(private readonly generator: (faker: Faker) => TValue) {
    super();
  }

  generate(mrng: fc.Random): fc.Value<TValue> {
    const randomizer: Randomizer = {
      next: () => (mrng.nextInt(0, 0x3ffffff) * 2 ** 27 + mrng.nextInt(0, 0x7ffffff)) / 2 ** 53,
      seed: () => {},
    };
    const customFaker = new Faker({ locale: base, randomizer });
    return new fc.Value(this.generator(customFaker), undefined);
  }

  canShrinkWithoutContext(_value: unknown): _value is TValue {
    return false;
  }

  shrink(): fc.Stream<fc.Value<TValue>> {
    return fc.Stream.nil();
  }
}

export function fakerToArb<TValue>(generator: (faker: Faker) => TValue): fc.Arbitrary<TValue> {
  return new FakerArbitrary(generator);
}
```
