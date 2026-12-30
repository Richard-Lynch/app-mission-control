import { cleanup, render, screen, within } from '@testing-library/react';
import { afterEach, describe, expect, test } from 'vitest';

import type { System } from '../domain/schemas.ts';
import { exampleItem, examples, fakeWorkstreamsApi } from '../test/fakeWorkstreamsApi.ts';
import { SessionsView } from './ListViews.tsx';
import { SystemView } from './SystemView.tsx';

async function open(answer: Partial<System> = {}) {
  const system = () => Promise.resolve({ ...examples.system, ...answer });
  render(<SystemView api={fakeWorkstreamsApi({ system })} />);
  return within(await screen.findByRole('region', { name: 'Data freshness' }));
}

afterEach(cleanup);

describe('the system view', () => {
  test('shows the Mac, whose the use is, and the age of the measurement', async () => {
    const banner = await open();
    expect(banner.getByText('System')).toBeVisible();
    expect(screen.getByText('Measured 15 s ago')).toBeVisible();
    const mac = within(screen.getByRole('list', { name: 'This Mac' }));
    expect(
      mac.getByText('42.5% of 10 cores busy. Load 4.12, 3.87, 3.50 (1, 5, 15 min)'),
    ).toBeVisible();
    expect(mac.getByText('21 GB of 32 GB used, 3.0 GB of it compressed')).toBeVisible();
    expect(mac.getByText('1.0 GB of 4.0 GB used')).toBeVisible();
    expect(mac.getByText('412 GB free of 1.0 TB')).toBeVisible();
    const rows = screen.getAllByRole('row').map((row) => row.textContent);
    expect(rows).toEqual([
      'Used byCPUMemoryProcesses',
      'Live sessions13.8%2.5 GB13',
      'Everything else26.1%18 GB512',
    ]);
    expect(screen.getByText(/Another 2\.6% of the CPU could not be traced/)).toBeVisible();
  });

  test('lists each live session with its share, the largest memory first', async () => {
    await open();
    const list = within(screen.getByRole('list', { name: 'Live sessions by memory' }));
    const [first, second] = list.getAllByRole('listitem');
    expect(first).toHaveTextContent('guidance-lead');
    expect(first).toHaveTextContent('CPU 12.5%, memory 1.9 GB, 9 processes');
    expect(second).toHaveTextContent('guidance-tests');
    expect(list.getAllByRole('link', { name: 'acme/rocket#1' })[0]).toHaveAttribute(
      'href',
      '#/workstreams/acme/rocket/1',
    );
  });

  test('says so when the Mac was never measured, and raises no alarm', async () => {
    const freshness = { ...examples.system.freshness, system: null };
    const banner = await open({ freshness, system: null });
    expect(screen.getByText(/has never reported/)).toBeVisible();
    expect(banner.queryByText('System')).toBeNull();
    expect(banner.queryByText('Never reported')).toBeNull();
  });

  test('with no session measured from a partial snapshot, it does not claim there is none', async () => {
    const { system, freshness } = examples.system;
    if (system === null || freshness.system === null) throw new Error('the example has a Mac');
    await open({
      freshness: { ...freshness, system: { ...freshness.system, complete: false } },
      system: { ...system, sessions: [] },
    });
    expect(screen.getByText(/System data is partial, so this may not be all/)).toBeVisible();
  });
});

test('a session row says what the session uses and when that was measured, or nothing', async () => {
  render(<SessionsView api={fakeWorkstreamsApi()} state="all" account={null} />);
  const tree = await screen.findByRole('list', { name: 'Sessions by team' });
  expect(tree).toHaveTextContent('CPU 12.5%, memory 1.9 GB, 9 processes, measured 15 s ago');
  const measured = within(tree).getAllByText(/^CPU /);
  expect(measured).toHaveLength(2);
  const loose = exampleItem(examples.sessions.teams, '33333333-3333-4333-8333-333333333333');
  expect(loose.resources).toBeNull();
});
