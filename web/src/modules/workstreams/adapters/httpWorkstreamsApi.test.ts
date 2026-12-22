import { expect, test, vi } from 'vitest';

import example from '../../../../../contract/examples/read-overview.json';
import { createHttpClient } from '../../../common/http.ts';
import { httpWorkstreamsApi } from './httpWorkstreamsApi.ts';

test('overview calls the module route and parses the answer', async () => {
  const send = vi.fn<typeof fetch>(() => Promise.resolve(Response.json(example)));
  await expect(httpWorkstreamsApi(createHttpClient(send)).overview()).resolves.toEqual(example);
  expect(send.mock.calls[0]?.[0]).toBe('/api/workstreams/overview');
});
