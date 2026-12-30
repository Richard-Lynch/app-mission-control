import { expect, test, vi } from 'vitest';

import milestones from '../../../../../contract/examples/read-milestones.json';
import overview from '../../../../../contract/examples/read-overview.json';
import pulls from '../../../../../contract/examples/read-pulls.json';
import sessions from '../../../../../contract/examples/read-sessions.json';
import workstream from '../../../../../contract/examples/read-workstream.json';
import { HttpError, NetworkError, ResponseShapeError } from '../../../common/errors.ts';
import type { WorkstreamsApi } from '../ports/WorkstreamsApi.ts';
import { NotAWorkstreamError } from '../ports/WorkstreamsApi.ts';
import { httpWorkstreamsApi } from './httpWorkstreamsApi.ts';

function answering(body: unknown, status = 200) {
  const send = vi.fn<typeof fetch>(() => Promise.resolve(Response.json(body, { status })));
  return { send, api: httpWorkstreamsApi(send) };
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

test('what is not a workstream is a 404 that keeps the freshness the API sent with it', async () => {
  const body = { detail: 'acme/rocket#99 is not a workstream', freshness: overview.freshness };
  const { send, api } = answering(body, 404);
  const error = await api.workstream('acme/rocket#99').catch((e: unknown) => e);
  expect(error).toBeInstanceOf(NotAWorkstreamError);
  expect(error).toMatchObject({
    status: 404,
    url: '/api/workstreams/items/acme/rocket/99',
    freshness: overview.freshness,
  });
  expect(send).toHaveBeenCalledTimes(1);
});

test('the 404 of an app with no GitHub snapshot says so: the source is null', async () => {
  const body = {
    detail: 'x is not a workstream',
    freshness: { github: null, sessions: null, system: null },
  };
  const { api } = answering(body, 404);
  await expect(api.workstream('acme/rocket#1')).rejects.toMatchObject({
    freshness: { github: null, sessions: null, system: null },
  });
});

test.each([[{ detail: 'Not Found' }], [{ detail: 'x', freshness: { github: 1 } }], ['<html>']])(
  'a 404 that carries no freshness (%j) is a plain HttpError',
  async (body) => {
    const { api } = answering(body, 404);
    const error = await api.workstream('acme/rocket#99').catch((e: unknown) => e);
    expect(error).toBeInstanceOf(HttpError);
    expect(error).not.toBeInstanceOf(NotAWorkstreamError);
    expect(error).toMatchObject({ status: 404 });
  },
);

test("a workstream's other failures are the shared client's: status, shape, network", async () => {
  await expect(answering({ detail: 'unreadable' }, 503).api.workstream('a/b#1')).rejects.toEqual(
    new HttpError('/api/workstreams/items/a/b/1', 503),
  );
  await expect(
    answering({ ...workstream, extra: 1 }).api.workstream('a/b#1'),
  ).rejects.toBeInstanceOf(ResponseShapeError);
  const send = vi.fn<typeof fetch>(() => Promise.reject(new Error('down')));
  await expect(httpWorkstreamsApi(send).workstream('a/b#1')).rejects.toBeInstanceOf(NetworkError);
});

test('another shape than the contract is refused, not rendered', async () => {
  const { api } = answering({ ...pulls, pulls: [{ ref: 'acme/rocket#5' }] });
  await expect(api.pulls()).rejects.toBeInstanceOf(ResponseShapeError);
});
