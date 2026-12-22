import { afterEach, beforeEach, expect, test, vi } from 'vitest';

import overview from '../../../../../contract/examples/read-overview.json';
import { NetworkError } from '../../../common/errors.ts';
import { createHttpClient } from '../../../common/http.ts';
import { POLL_MS } from '../domain/rules.ts';
import { httpWorkstreamsApi } from './httpWorkstreamsApi.ts';
import { REQUEST_TIMEOUT_MS, timeoutFetch } from './timeoutFetch.ts';

beforeEach(() => {
  vi.useFakeTimers();
});

afterEach(() => {
  vi.useRealTimers();
});

test('the bound is below the poll interval', () => {
  expect(REQUEST_TIMEOUT_MS).toBeLessThan(POLL_MS);
});

test('an answer in time passes through, and no timer is left behind', async () => {
  const send = vi.fn<typeof fetch>(() => Promise.resolve(Response.json(overview)));
  const api = httpWorkstreamsApi(createHttpClient(timeoutFetch(send)));
  await expect(api.overview()).resolves.toEqual(overview);
  expect(send.mock.calls[0]?.[1]).toMatchObject({ headers: { accept: 'application/json' } });
  expect(send.mock.calls[0]?.[1]?.signal?.aborted).toBe(false);
  expect(vi.getTimerCount()).toBe(0);
});

test('a request that never answers fails like a network error, and is aborted', async () => {
  const send = vi.fn<typeof fetch>(() => new Promise(() => null));
  const api = httpWorkstreamsApi(createHttpClient(timeoutFetch(send)));
  const outcome = api.overview().catch((error: unknown) => error);

  await vi.advanceTimersByTimeAsync(REQUEST_TIMEOUT_MS - 1);
  expect(send.mock.calls[0]?.[1]?.signal?.aborted).toBe(false);
  await vi.advanceTimersByTimeAsync(1);
  expect(await outcome).toBeInstanceOf(NetworkError);
  expect(send.mock.calls[0]?.[1]?.signal?.aborted).toBe(true);
});

test('a request that fails at once fails at once, with no timer left behind', async () => {
  const send = vi.fn<typeof fetch>(() => Promise.reject(new TypeError('fetch failed')));
  const api = httpWorkstreamsApi(createHttpClient(timeoutFetch(send, 5000)));
  await expect(api.overview()).rejects.toBeInstanceOf(NetworkError);
  expect(vi.getTimerCount()).toBe(0);
});

test('the default sender is the global fetch', async () => {
  const send = vi.fn<typeof fetch>(() => Promise.resolve(Response.json(overview)));
  vi.stubGlobal('fetch', send);
  const response = await timeoutFetch()('/api/workstreams/overview');
  expect(response.ok).toBe(true);
  expect(send).toHaveBeenCalledOnce();
});
