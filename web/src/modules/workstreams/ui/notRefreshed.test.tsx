// An empty list under a "Not refreshed" banner: it is what the last answer said, so it never says
// there is nothing outright (Frame.tsx, `Empty`, and the attention list's own empty state).
import { act, render, screen, within } from '@testing-library/react';
import { afterEach, beforeEach, expect, test, vi } from 'vitest';

import { NetworkError } from '../../../common/errors.ts';
import { ANSWER_BACKSTOP_S, POLL_MS } from '../domain/rules.ts';
import type { SourceFreshness } from '../domain/schemas.ts';
import type { WorkstreamsApi } from '../ports/WorkstreamsApi.ts';
import { examples, fakeWorkstreamsApi } from '../test/fakeWorkstreamsApi.ts';
import { Empty } from './Frame.tsx';
import { MilestonesView, SessionsView } from './ListViews.tsx';
import { OverviewView } from './OverviewView.tsx';

const current: SourceFreshness = {
  collected_at: '2026-01-01T12:00:00Z',
  age_s: 60,
  stale: false,
  stale_after_s: 900,
  complete: true,
  errors: [],
};
const healthy = { github: current, sessions: current, system: null };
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

test('no answer until a source passes its stale limit, with no failure yet: the same', async () => {
  // 880 s old when answered, against the limit the answer names (900 s).
  const old = { ...current, age_s: 880 };
  const milestones = vi
    .fn<WorkstreamsApi['milestones']>()
    .mockResolvedValueOnce({
      freshness: { github: old, sessions: current, system: null },
      milestones: [],
    })
    .mockReturnValue(new Promise(() => null));
  render(<MilestonesView api={fakeWorkstreamsApi({ milestones })} />);
  await pass(0);
  expect(screen.getByText('No milestones.')).toBeInTheDocument();

  // At the limit, still said.
  await pass((old.stale_after_s - old.age_s) * 1000);
  expect(sources()).toEqual(['source source--current', 'source source--current']);
  expect(screen.getByText('No milestones.')).toBeInTheDocument();

  await pass(5000);
  expect(screen.queryByRole('alert')).toBeNull();
  expect(sources()).toEqual(['source source--unrefreshed', 'source source--current']);
  expect(screen.getByText(`No milestones. ${DOUBT}`)).toBeInTheDocument();
});

test('no answer for two poll intervals, every source far from its limit: the same', async () => {
  const milestones = vi
    .fn<WorkstreamsApi['milestones']>()
    .mockResolvedValueOnce({ freshness: healthy, milestones: [] })
    .mockReturnValue(new Promise(() => null));
  render(<MilestonesView api={fakeWorkstreamsApi({ milestones })} />);
  await pass(ANSWER_BACKSTOP_S * 1000);
  expect(sources()).toEqual(['source source--current', 'source source--current']);
  expect(screen.getByText('No milestones.')).toBeInTheDocument();

  await pass(5000);
  expect(screen.queryByRole('alert')).toBeNull();
  expect(sources()).toEqual(['source source--unrefreshed', 'source source--unrefreshed']);
  expect(screen.getByText(`No milestones. ${DOUBT}`)).toBeInTheDocument();
});

test('filters that match no session: the sentence carries the same doubt', async () => {
  const sessions = vi
    .fn<WorkstreamsApi['sessions']>()
    .mockResolvedValueOnce({ ...examples.sessions, freshness: healthy })
    .mockRejectedValue(new NetworkError('/api/workstreams/sessions', null));
  render(<SessionsView api={fakeWorkstreamsApi({ sessions })} state="busy" account="a2" />);
  await pass(0);
  // Refreshed, and the sessions current: no session matches, and that is all there is to say.
  expect(screen.getByText('No session matches these filters.')).toBeInTheDocument();

  await pass(POLL_MS);
  expect(screen.queryByText('No session matches these filters.')).toBeNull();
  const said = screen.getByText(`No session matches these filters. ${DOUBT}`);
  expect(within(said).getByRole('link', { name: 'Show every session' })).toBeInTheDocument();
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
