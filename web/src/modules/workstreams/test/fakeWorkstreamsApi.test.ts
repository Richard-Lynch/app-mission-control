import { expect, test } from 'vitest';

import milestones from '../../../../../contract/examples/read-milestones.json';
import overview from '../../../../../contract/examples/read-overview.json';
import pulls from '../../../../../contract/examples/read-pulls.json';
import sessions from '../../../../../contract/examples/read-sessions.json';
import workstream from '../../../../../contract/examples/read-workstream.json';
import { NetworkError } from '../../../common/errors.ts';
import { NotAWorkstreamError } from '../ports/WorkstreamsApi.ts';
import {
  exampleItem,
  examples,
  failingWorkstreamsApi,
  fakeWorkstreamsApi,
  itemRef,
  nth,
} from './fakeWorkstreamsApi.ts';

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
    return { freshness: { github: null, sessions: null, system: null }, pulls: [] };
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

test('an example item is found by what names it, wherever it is in its list', () => {
  const pull = exampleItem(examples.pulls.pulls, 'acme/rocket#5');
  expect(pull.title).toBe('Guidance loop');
  expect(exampleItem([...examples.pulls.pulls].reverse(), 'acme/rocket#5')).toBe(pull);
  expect(exampleItem(pulls.pulls, 'acme/rocket#5').title).toBe('Guidance loop'); // the JSON itself
  const lead = exampleItem(examples.sessions.teams, '11111111-1111-4111-8111-111111111111');
  expect(lead.name).toBe('guidance-lead');
  expect(exampleItem(lead.children, '22222222-2222-4222-8222-222222222222').name).toBe(
    'guidance-tests',
  );
  expect(exampleItem(examples.overview.workstreams, 'acme/rocket#1').repo).toBe('acme/rocket');
  expect(exampleItem(examples.milestones.milestones, 'acme/rocket/milestone/1').title).toBe(
    'First flight',
  );
  expect(exampleItem(examples.overview.unattached, 'acme/launchpad').open_pulls).toBe(1);
});

test('an example item that is not there, or is there twice, is an error that names what is', () => {
  const { pulls: list } = examples.pulls;
  expect(() => exampleItem(list, 'acme/rocket#404')).toThrow(
    /^0 items named acme\/rocket#404 among: .*acme\/launchpad#9/,
  );
  expect(() => exampleItem([...list, ...list], 'acme/rocket#5')).toThrow(/^2 items named/);
  expect(itemRef({})).toBeNull();
  expect(() => exampleItem([{}], 'x')).toThrow('0 items named x among: (unnamed)');
});
