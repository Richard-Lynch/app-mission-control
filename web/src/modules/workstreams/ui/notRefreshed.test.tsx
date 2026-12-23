// An empty list under a "Not refreshed" banner: it is what the last answer said, so it never says
// there is nothing outright (Frame.tsx, `Empty`, and the attention list's own empty state).
import { act, render, screen, within } from '@testing-library/react';
import { afterEach, beforeEach, expect, test, vi } from 'vitest';

import { NetworkError } from '../../../common/errors.ts';
import { POLL_MS } from '../domain/rules.ts';
import type { SourceFreshness } from '../domain/schemas.ts';
import type { WorkstreamsApi } from '../ports/WorkstreamsApi.ts';
import { examples, fakeWorkstreamsApi } from '../test/fakeWorkstreamsApi.ts';
import { Empty } from './Frame.tsx';
import { MilestonesView } from './ListViews.tsx';
import { OverviewView } from './OverviewView.tsx';

const current: SourceFreshness = {
  collected_at: '2026-01-01T12:00:00Z',
  age_s: 60,
  stale: false,
  stale_after_s: 900,
  complete: true,
  errors: [],
};
const healthy = { github: current, sessions: current };
const empty = { ...examples.overview, freshness: healthy, attention: [], workstreams: [] };
const DOUBT = 'But this page is not refreshed, so this may not be all.';

async function pass(ms: number) {
  await act(async () => {
    await vi.advanceTimersByTimeAsync(ms);
  });
}

function sources(): string[] {
  return within(screen.getByRole('region', { name: 'Data freshness' }))
    .getAllByRole('listitem')
    .map((cell) => cell.className);
}

beforeEach(() => {
  vi.useFakeTimers();
});

afterEach(() => {
  vi.useRealTimers();
});

test('a refresh fails: the empty lists stop saying there is nothing outright', async () => {
  const overview = vi
    .fn<WorkstreamsApi['overview']>()
    .mockResolvedValueOnce(empty)
    .mockRejectedValue(new NetworkError('/api/workstreams/overview', null));
  render(<OverviewView api={fakeWorkstreamsApi({ overview })} />);
  await pass(0);
  // Refreshed, and every source current: nothing is nothing.
  expect(screen.getByText('Nothing needs you right now.')).toBeInTheDocument();
  expect(screen.getByText('No workstreams: no open issue has sub-issues.')).toBeInTheDocument();

  await pass(POLL_MS);
  expect(sources()).toEqual(['source source--unrefreshed', 'source source--unrefreshed']);
  expect(screen.getByText(`Nothing needs you right now. ${DOUBT}`)).toBeInTheDocument();
  expect(
    screen.getByText(`No workstreams: no open issue has sub-issues. ${DOUBT}`),
  ).toBeInTheDocument();
  expect(screen.queryByText('Nothing needs you right now.')).toBeNull();
  expect(screen.queryByText('No workstreams: no open issue has sub-issues.')).toBeNull();
});

test('no answer until the sources pass their stale limit, with no failure yet: the same', async () => {
  const milestones = vi
    .fn<WorkstreamsApi['milestones']>()
    .mockResolvedValueOnce({ freshness: healthy, milestones: [] })
    .mockReturnValue(new Promise(() => null));
  render(<MilestonesView api={fakeWorkstreamsApi({ milestones })} />);
  await pass(0);
  expect(screen.getByText('No milestones.')).toBeInTheDocument();

  // 60 s old when answered, against the limit the answer names (900 s): at the limit, still said.
  await pass((current.stale_after_s - current.age_s) * 1000);
  expect(sources()).toEqual(['source source--current', 'source source--current']);
  expect(screen.getByText('No milestones.')).toBeInTheDocument();

  await pass(5000);
  expect(screen.queryByRole('alert')).toBeNull();
  expect(sources()).toEqual(['source source--unrefreshed', 'source source--unrefreshed']);
  expect(screen.getByText(`No milestones. ${DOUBT}`)).toBeInTheDocument();
});

test('the next good answer says nothing outright again', async () => {
  const overview = vi
    .fn<WorkstreamsApi['overview']>()
    .mockResolvedValueOnce(empty)
    .mockRejectedValueOnce(new NetworkError('/api/workstreams/overview', null))
    .mockResolvedValue(empty);
  render(<OverviewView api={fakeWorkstreamsApi({ overview })} />);
  await pass(POLL_MS);
  expect(screen.getByText(`Nothing needs you right now. ${DOUBT}`)).toBeInTheDocument();
  await pass(POLL_MS);
  expect(screen.getByText('Nothing needs you right now.')).toBeInTheDocument();
});

test('outside a view there is no request to be late: the sources alone decide', () => {
  render(<Empty nothing="No milestones." freshness={healthy} sources={['github']} />);
  expect(screen.getByText('No milestones.')).toBeInTheDocument();
});
