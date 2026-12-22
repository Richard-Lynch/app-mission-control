import { expect, test, vi } from 'vitest';

import milestones from '../../../../../contract/examples/read-milestones.json';
import overview from '../../../../../contract/examples/read-overview.json';
import pulls from '../../../../../contract/examples/read-pulls.json';
import sessions from '../../../../../contract/examples/read-sessions.json';
import workstream from '../../../../../contract/examples/read-workstream.json';
import { HttpError, ResponseShapeError } from '../../../common/errors.ts';
import { createHttpClient } from '../../../common/http.ts';
import type { WorkstreamsApi } from '../ports/WorkstreamsApi.ts';
import { httpWorkstreamsApi } from './httpWorkstreamsApi.ts';

function answering(body: unknown, status = 200) {
  const send = vi.fn<typeof fetch>(() => Promise.resolve(Response.json(body, { status })));
  return { send, api: httpWorkstreamsApi(createHttpClient(send)) };
}

test.each<[string, (api: WorkstreamsApi) => Promise<unknown>, unknown]>([
  ['/api/workstreams/overview', (api) => api.overview(), overview],
  ['/api/workstreams/items/acme/rocket/1', (api) => api.workstream('acme/rocket#1'), workstream],
  ['/api/workstreams/sessions', (api) => api.sessions(), sessions],
  ['/api/workstreams/milestones', (api) => api.milestones(), milestones],
  ['/api/workstreams/pulls', (api) => api.pulls(), pulls],
])('GET %s answers its example, parsed', async (path, call, example) => {
  const { send, api } = answering(example);
  await expect(call(api)).resolves.toEqual(example);
  expect(send).toHaveBeenCalledExactlyOnceWith(path, { headers: { accept: 'application/json' } });
});

test('every call is a GET: the app never writes', async () => {
  const { send, api } = answering(overview);
  await api.overview();
  expect(send.mock.calls[0]?.[1]).not.toHaveProperty('method');
  expect(send.mock.calls[0]?.[1]).not.toHaveProperty('body');
});

test('what is not a workstream is a 404, as an HttpError', async () => {
  const { api } = answering({ detail: 'not a workstream' }, 404);
  await expect(api.workstream('acme/rocket#99')).rejects.toMatchObject({ status: 404 });
  await expect(api.workstream('acme/rocket#99')).rejects.toBeInstanceOf(HttpError);
});

test('another shape than the contract is refused, not rendered', async () => {
  const { api } = answering({ ...pulls, pulls: [{ ref: 'acme/rocket#5' }] });
  await expect(api.pulls()).rejects.toBeInstanceOf(ResponseShapeError);
});
