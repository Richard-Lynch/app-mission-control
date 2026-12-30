// What happens when the tab is shown again: the ask that was skipped because a request was still
// out is sent when that request settles, the ages on screen are counted again at once, and until
// the re-ask is answered an answer from before the tab was hidden is not called current.
import { act, render, screen, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, test, vi } from 'vitest';

import type { Overview, SourceFreshness } from '../domain/schemas.ts';
import type { WorkstreamsApi } from '../ports/WorkstreamsApi.ts';
import { examples, fakeWorkstreamsApi } from '../test/fakeWorkstreamsApi.ts';
import { OverviewView } from './OverviewView.tsx';
import { POLL_MS, TICK_MS, useNow, usePolled } from './usePolled.ts';

function Probe({ load }: { load: () => Promise<number> }) {
  const { data, failure } = usePolled(load);
  return (
    <p>
      data {String(data)}, {failure === null ? 'fine' : `failed ${String(failure.error)}`}
    </p>
  );
}

function Clock() {
  return <p>{useNow()}</p>;
}

async function pass(ms: number) {
  await act(async () => {
    await vi.advanceTimersByTimeAsync(ms);
  });
}

function show(tab: DocumentVisibilityState) {
  vi.spyOn(document, 'visibilityState', 'get').mockReturnValue(tab);
  act(() => {
    document.dispatchEvent(new Event('visibilitychange'));
  });
}

/** A load whose requests are answered by hand, in order. */
function slow() {
  const out: { resolve: (value: number) => void; reject: (reason: unknown) => void }[] = [];
  const load = vi.fn(
    () =>
      new Promise<number>((resolve, reject) => {
        out.push({ resolve, reject });
      }),
  );
  return { load, out };
}

beforeEach(() => {
  vi.useFakeTimers();
});

afterEach(() => {
  vi.useRealTimers();
});

test('shown again while a request is out: the skipped ask is sent as soon as it settles', async () => {
  const { load, out } = slow();
  render(<Probe load={load} />);
  show('hidden');
  show('visible');
  // Not beside the request still out.
  await pass(1000);
  expect(load).toHaveBeenCalledTimes(1);

  out[0]?.resolve(1);
  await pass(0);
  expect(screen.getByText('data 1, fine')).toBeInTheDocument();
  // At once, not at the next tick.
  expect(load).toHaveBeenCalledTimes(2);

  out[1]?.resolve(2);
  await pass(0);
  expect(screen.getByText('data 2, fine')).toBeInTheDocument();
  // One ask was owed, not one after every answer; the interval runs from that ask.
  expect(load).toHaveBeenCalledTimes(2);
  await pass(POLL_MS - 1);
  expect(load).toHaveBeenCalledTimes(2);
  await pass(1);
  expect(load).toHaveBeenCalledTimes(3);
});

test('the skipped ask is sent when the request out fails, too', async () => {
  const { load, out } = slow();
  render(<Probe load={load} />);
  show('hidden');
  show('visible');

  out[0]?.reject('timed out');
  await pass(0);
  expect(screen.getByText('data null, failed timed out')).toBeInTheDocument();
  expect(load).toHaveBeenCalledTimes(2);
});

test('hidden again before the request settles: nothing is owed until the tab is next shown', async () => {
  const { load, out } = slow();
  render(<Probe load={load} />);
  show('hidden');
  show('visible');
  show('hidden');

  out[0]?.resolve(1);
  await pass(10 * POLL_MS);
  expect(load).toHaveBeenCalledTimes(1);

  show('visible');
  await pass(0);
  expect(load).toHaveBeenCalledTimes(2);
});

test('a tick skipped while a request is out is not owed: only being shown again is', async () => {
  const { load, out } = slow();
  render(<Probe load={load} />);
  await pass(2 * POLL_MS);
  expect(load).toHaveBeenCalledTimes(1);

  out[0]?.resolve(1);
  await pass(0);
  expect(load).toHaveBeenCalledTimes(1);
});

test('the view gone before the request settles: the owed ask is never sent', async () => {
  const { load, out } = slow();
  const view = render(<Probe load={load} />);
  show('hidden');
  show('visible');
  view.unmount();

  out[0]?.resolve(1);
  await pass(10 * POLL_MS);
  expect(load).toHaveBeenCalledTimes(1);
});

describe('shown again after a long time hidden (design W5)', () => {
  // Far from its own stale limit: 60 s old against half an hour, so 20 minutes hidden do not
  // pass it. Only the age of the answer on the page says its rows are old.
  const source: SourceFreshness = {
    collected_at: '2026-01-01T12:00:00Z',
    age_s: 60,
    stale: false,
    stale_after_s: 1800,
    complete: true,
    errors: [],
  };
  const answer = {
    ...examples.overview,
    freshness: { github: source, sessions: source, system: null },
    attention: [],
  };
  const HIDDEN_MS = 20 * 60_000;

  function cells(): string[] {
    return within(screen.getByRole('region', { name: 'Data freshness' }))
      .getAllByRole('listitem')
      .map((cell) => cell.textContent);
  }

  /** An overview whose requests are answered by hand, in order. */
  function asked() {
    const out: ((value: Overview) => void)[] = [];
    const overview = vi.fn<WorkstreamsApi['overview']>(
      () =>
        new Promise<Overview>((resolve) => {
          out.push(resolve);
        }),
    );
    return { overview, out };
  }

  test('while the re-ask is out, old rows are not called current', async () => {
    vi.setSystemTime(new Date('2026-01-01T12:01:00Z'));
    const { overview, out } = asked();
    render(<OverviewView api={fakeWorkstreamsApi({ overview })} />);
    out[0]?.(answer);
    await pass(0);
    expect(cells()).toEqual([
      'GitHubCurrentCollected 1 min ago',
      'SessionsCurrentCollected 1 min ago',
    ]);
    expect(screen.getByText('Nothing needs you right now.')).toBeInTheDocument();

    // A hidden tab asks nothing and its timers stand still.
    show('hidden');
    vi.setSystemTime(Date.now() + HIDDEN_MS);
    show('visible');
    await pass(0);

    // The re-ask is out, and what is on the page is 20 minutes old.
    expect(overview).toHaveBeenCalledTimes(2);
    expect(screen.queryByRole('alert')).toBeNull();
    expect(cells()).toEqual([
      'GitHubNot refreshedCollected 21 min ago',
      'SessionsNot refreshedCollected 21 min ago',
    ]);
    expect(
      screen.getByText(
        'Nothing needs you right now. But this page is not refreshed, so this may not be all.',
      ),
    ).toBeInTheDocument();

    // Its answer is the current state again.
    out[1]?.(answer);
    await pass(0);
    expect(cells()).toEqual([
      'GitHubCurrentCollected 1 min ago',
      'SessionsCurrentCollected 1 min ago',
    ]);
    expect(screen.getByText('Nothing needs you right now.')).toBeInTheDocument();
  });

  test('while the re-ask is owed, behind a request sent before the tab was hidden: the same', async () => {
    vi.setSystemTime(new Date('2026-01-01T12:01:00Z'));
    const { overview, out } = asked();
    render(<OverviewView api={fakeWorkstreamsApi({ overview })} />);
    out[0]?.(answer);
    await pass(POLL_MS);
    expect(overview).toHaveBeenCalledTimes(2);

    show('hidden');
    vi.setSystemTime(Date.now() + HIDDEN_MS);
    show('visible');
    await pass(0);

    // Nothing is sent beside the request still out; the page does not vouch for its rows.
    expect(overview).toHaveBeenCalledTimes(2);
    expect(cells()).toEqual([
      'GitHubNot refreshedCollected 21 min ago',
      'SessionsNot refreshedCollected 21 min ago',
    ]);
  });
});

test('ages are counted again at once when the tab is shown again', async () => {
  vi.setSystemTime(new Date('2026-01-01T12:00:00Z'));
  const start = Date.now();
  const { unmount } = render(<Clock />);
  expect(screen.getByText(String(start))).toBeInTheDocument();

  // A hidden tab's timers are slowed or stopped by the browser: an hour passes and none has run.
  show('hidden');
  vi.setSystemTime(start + 3_600_000);
  expect(screen.getByText(String(start))).toBeInTheDocument();

  show('visible');
  expect(screen.getByText(String(start + 3_600_000))).toBeInTheDocument();

  // And the clock goes on ticking from there.
  await pass(TICK_MS);
  expect(screen.getByText(String(start + 3_600_000 + TICK_MS))).toBeInTheDocument();

  unmount();
  expect(vi.getTimerCount()).toBe(0);
  // Nothing is listening after the view has gone.
  show('visible');
});
