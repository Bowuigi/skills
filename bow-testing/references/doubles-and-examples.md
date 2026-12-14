# Test doubles and examples

Consult this reference when deciding what to stub, designing testable boundaries, or reviewing tests for coupling and tautologies.

## Good and bad tests

### Observable behavior versus internal calls

```ts
// Good: tests observable behavior through the public seam
describe('checkout', () => {
  it('should confirm a valid cart', async () => {
    const cart = createCart();
    cart.add(product);

    const result = await checkout(cart, paymentStub);

    expect(result.status).toBe('confirmed');
  });
});

// Bad: asserts on internal collaborator calls
describe('checkout', () => {
  it('should call paymentService.process', async () => {
    const paymentMock = { process: vi.fn() };

    await checkout(cart, paymentMock);

    expect(paymentMock.process).toHaveBeenCalledWith(cart.total);
  });
});
```

### Public seam versus side-channel inspection

```ts
// Good: reads state back through the public seam
describe('createUser', () => {
  it('should make the new user retrievable', async () => {
    const user = await createUser({ name: 'Alice' });

    const retrieved = await getUser(user.id);

    expect(retrieved.name).toBe('Alice');
  });
});

// Bad: bypasses the public API to query storage directly
describe('createUser', () => {
  it('should insert a row in the users table', async () => {
    await createUser({ name: 'Alice' });

    const row = await db.query('SELECT * FROM users WHERE name = ?', ['Alice']);

    expect(row).toBeDefined();
  });
});
```

### Independent expected value versus tautology

```ts
// Good: expected value is an independent literal
describe('calculateTotal', () => {
  it('should sum line item prices', () => {
    const items = [{ price: 10 }, { price: 5 }];

    const total = calculateTotal(items);

    expect(total).toBe(15);
  });
});

// Bad: expected value duplicates the implementation formula
describe('calculateTotal', () => {
  it('should sum line item prices', () => {
    const items = [{ price: 10 }, { price: 5 }];
    const expected = items.reduce((sum, item) => sum + item.price, 0);

    const total = calculateTotal(items);

    expect(total).toBe(expected);
  });
});
```

## Boundary-only doubles

Use test doubles at system boundaries only:

- External HTTP APIs (stub with `msw` or an injected client).
- System time and randomness.
- Databases when a real in-memory or ephemeral test database is impractical.
- File system boundaries when temporary directories are impractical.

Keep your own modules, classes, and internal collaborators real. Prefer stubs (alternate implementations) over mocks (call-count or call-order assertions). Call counts are internal details that break during harmless refactors.

Anchor every boundary double to an independent source of truth: recorded responses, upstream types, or contract tests. That prevents mock drift.

## Designing testable boundaries

### Inject external dependencies

Pass external clients as parameters instead of instantiating them inside the function:

```ts
// Easy to stub at the boundary
function processPayment(order: Order, paymentClient: PaymentClient) {
  return paymentClient.charge(order.total);
}

// Hard to test without module patching
function processPayment(order: Order) {
  const client = new StripeClient(process.env.STRIPE_KEY);
  return client.charge(order.total);
}
```

### Prefer SDK-style functions over generic fetchers

Give each external operation its own typed method so tests return one concrete shape without conditional branching:

```ts
// Good: each endpoint has its own typed method
const api = {
  getUser: (id: string) => fetch(`/users/${id}`),
  getOrders: (userId: string) => fetch(`/users/${userId}/orders`),
  createOrder: (data: NewOrder) => fetch('/orders', { method: 'POST', body: JSON.stringify(data) }),
};

// Bad: stubbing requires URL-matching conditionals inside the double
const api = {
  request: (endpoint: string, init?: RequestInit) => fetch(endpoint, init),
};
```

## Resetting state in Vitest

If tests alter mocks, spies, environment variables, or globals, reset them in `beforeEach`. When `vitest.config.ts` enables automatic resets, manual cleanup in `beforeEach` is unnecessary:

```ts
export default defineConfig({
  test: {
    mockReset: true,
    unstubEnvs: true,
    unstubGlobals: true,
  },
});
```
