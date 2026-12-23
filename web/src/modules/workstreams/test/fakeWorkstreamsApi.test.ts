import { expect, test } from 'vitest';

import milestones from '../../../../../contract/examples/read-milestones.json';
import overview from '../../../../../contract/examples/read-overview.json';
import pulls from '../../../../../contract/examples/read-pulls.json';
import sessions from '../../../../../contract/examples/read-sessions.json';
import workstream from '../../../../../contract/examples/read-workstream.json';
import { NetworkError } from '../../../common/errors.ts';
import { NotAWorkstreamError } from '../ports/WorkstreamsApi.ts';
import { examples, failingWorkstreamsApi, fakeWorkstreamsApi, nth } from './fakeWorkstreamsApi.ts';

test('the fake serves the committed examples, one per endpoint', async () => {
  const api = fakeWorkstreamsApi();
  await expect(api.overview()).resolves.toEqual(overview);
  await expect(api.workstream('acme/rocket#1')).resolves.toEqual(workstream);
  await expect(api.sessions()).resolves.toEqual(sessions);
  await expect(api.milestones()).resolves.toEqual(milestones);
  await expect(api.pulls()).resolves.toEqual(pulls);
});

test('as the API, it answers 404 for what is not a workstream', async () => {
  const error = await fakeWorkstreamsApi()
    .workstream('acme/launchpad#7')
    .catch((e: unknown) => e);
  expect(error).toBeInstanceOf(NotAWorkstreamError);
  expect(error).toMatchObject({
    status: 404,
    url: '/api/workstreams/items/acme/launchpad/7',
    freshness: examples.overview.freshness,
  });
});

test('a test can answer one call differently', async () => {
  const empty = { ...fakeEmptyPulls() };
  const api = fakeWorkstreamsApi({ pulls: () => Promise.resolve(empty) });
  await expect(api.pulls()).resolves.toEqual(empty);
  await expect(api.overview()).resolves.toEqual(overview);

  function fakeEmptyPulls() {
    return { freshness: { github: null, sessions: null }, pulls: [] };
  }
});

test('the failing fake fails every call', async () => {
  const down = new NetworkError('/api/workstreams', null);
  const api = failingWorkstreamsApi(down);
  for (const call of [
    api.overview(),
    api.workstream('acme/rocket#1'),
    api.sessions(),
    api.milestones(),
    api.pulls(),
  ]) {
    await expect(call).rejects.toBe(down);
  }
});

test('nth hands back the item or throws', () => {
  expect(nth(['a', 'b'], 1)).toBe('b');
  expect(() => nth(['a'], 3)).toThrow('no item 3 in a list of 1');
});
