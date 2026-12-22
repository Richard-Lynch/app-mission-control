import { expect, test, vi } from 'vitest';

import { createHttpClient } from '../../../common/http.ts';
import { httpHelloApi } from './httpHelloApi.ts';

test('echo calls the module route and parses the answer', async () => {
  const echo = { text: 'Ada', received_at: '2026-01-01T00:00:00Z' };
  const send = vi.fn<typeof fetch>(() => Promise.resolve(Response.json(echo)));
  await expect(httpHelloApi(createHttpClient(send)).echo('Ada')).resolves.toEqual(echo);
  expect(send.mock.calls[0]?.[0]).toBe('/api/hello/echo?text=Ada');
});
