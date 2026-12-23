// timeoutFetch and a caller's own abort signal: it is honoured as well as the bound.
import { afterEach, beforeEach, expect, test, vi } from 'vitest';

import overview from '../../../../../contract/examples/read-overview.json';
import { REQUEST_TIMEOUT_MS, timeoutFetch } from './timeoutFetch.ts';

const URL = '/api/workstreams/overview';

beforeEach(() => {
  vi.useFakeTimers();
});

afterEach(() => {
  vi.useRealTimers();
});

/** What a promise came to, without waiting for it. */
function watch(promise: Promise<unknown>): { outcome: unknown } {
  const seen: { outcome: unknown } = { outcome: 'pending' };
  promise.then(
    (value) => (seen.outcome = value),
    (error: unknown) => (seen.outcome = error),
  );
  return seen;
}

test("the caller's signal aborts a request that is out, with the caller's reason", async () => {
  const send = vi.fn<typeof fetch>(() => new Promise(() => null));
  const caller = new AbortController();
  const seen = watch(timeoutFetch(send)(URL, { signal: caller.signal }));
  await vi.advanceTimersByTimeAsync(1000);
  expect(seen.outcome).toBe('pending');
  expect(send.mock.calls[0]?.[1]?.signal?.aborted).toBe(false);

  const gone = new Error('the view has gone');
  caller.abort(gone);
  await vi.advanceTimersByTimeAsync(0);
  expect(seen.outcome).toBe(gone);
  // The request itself is aborted, with the same reason, and the bound's timer is not left behind.
  expect(send.mock.calls[0]?.[1]?.signal?.aborted).toBe(true);
  expect(send.mock.calls[0]?.[1]?.signal?.reason).toBe(gone);
  expect(vi.getTimerCount()).toBe(0);
});

test('the sender is not handed the caller’s signal but one that both the caller and the bound abort', async () => {
  const send = vi.fn<typeof fetch>(() => new Promise(() => null));
  const caller = new AbortController();
  const seen = watch(timeoutFetch(send)(URL, { signal: caller.signal, method: 'GET' }));
  expect(send.mock.calls[0]?.[1]?.signal).not.toBe(caller.signal);
  expect(send.mock.calls[0]?.[1]).toMatchObject({ method: 'GET' });

  // The bound still holds when the caller never aborts.
  await vi.advanceTimersByTimeAsync(REQUEST_TIMEOUT_MS);
  expect(seen.outcome).toEqual(new Error(`no answer within ${String(REQUEST_TIMEOUT_MS)} ms`));
  expect(send.mock.calls[0]?.[1]?.signal?.aborted).toBe(true);
  expect(caller.signal.aborted).toBe(false);
});

test('a signal aborted before the request is sent: nothing is sent', async () => {
  const send = vi.fn<typeof fetch>(() => Promise.resolve(Response.json(overview)));
  const caller = new AbortController();
  const early = new Error('never mind');
  caller.abort(early);
  await expect(timeoutFetch(send)(URL, { signal: caller.signal })).rejects.toBe(early);
  expect(send).not.toHaveBeenCalled();
  expect(vi.getTimerCount()).toBe(0);
});

test('an abort with a reason that is not an Error is still an Error, with the reason as its cause', async () => {
  const send = vi.fn<typeof fetch>(() => new Promise(() => null));
  const caller = new AbortController();
  const seen = watch(timeoutFetch(send)(URL, { signal: caller.signal }));
  caller.abort('stop');
  await vi.advanceTimersByTimeAsync(0);
  expect(seen.outcome).toBeInstanceOf(Error);
  expect(seen.outcome).toMatchObject({ message: 'the request was aborted', cause: 'stop' });
});

test('an answer in time passes through, and the caller’s signal is let go of', async () => {
  const send = vi.fn<typeof fetch>(() => Promise.resolve(Response.json(overview)));
  const caller = new AbortController();
  const stopListening = vi.spyOn(caller.signal, 'removeEventListener');
  const response = await timeoutFetch(send)(URL, { signal: caller.signal });
  await expect(response.json()).resolves.toEqual(overview);
  expect(stopListening).toHaveBeenCalledWith('abort', expect.any(Function));
  expect(vi.getTimerCount()).toBe(0);

  // An abort after the answer aborts nothing: the request is over.
  caller.abort();
  expect(send.mock.calls[0]?.[1]?.signal?.aborted).toBe(false);
});
