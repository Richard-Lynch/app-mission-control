import { act, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, expect, test, vi } from 'vitest';

import { POLL_MS, useNow, usePolled } from './usePolled.ts';

function Probe({ load, intervalMs }: { load: () => Promise<number>; intervalMs?: number }) {
  const { data, failure } = usePolled(load, intervalMs);
  return (
    <p>
      data {String(data)}, {failure === null ? 'fine' : `failed ${String(failure.error)}`}
    </p>
  );
}

function Clock() {
  return <p>{useNow()}</p>;
}

/** Let the pending promises and the timers due in `ms` run. */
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

beforeEach(() => {
  vi.useFakeTimers();
});

afterEach(() => {
  vi.useRealTimers();
});

test('the default interval is 30 seconds', () => {
  expect(POLL_MS).toBe(30_000);
});

test('it asks at once, then every 30 seconds', async () => {
  let answer = 0;
  const load = vi.fn(() => Promise.resolve((answer += 1)));
  render(<Probe load={load} />);
  expect(screen.getByText('data null, fine')).toBeInTheDocument();

  await pass(0);
  expect(screen.getByText('data 1, fine')).toBeInTheDocument();

  await pass(29_999);
  expect(load).toHaveBeenCalledTimes(1);
  await pass(1);
  expect(load).toHaveBeenCalledTimes(2);
  expect(screen.getByText('data 2, fine')).toBeInTheDocument();

  await pass(60_000);
  expect(load).toHaveBeenCalledTimes(4);
});

test('the interval can be set', async () => {
  const load = vi.fn(() => Promise.resolve(1));
  render(<Probe load={load} intervalMs={1000} />);
  await pass(3000);
  expect(load).toHaveBeenCalledTimes(4);
});

test('a hidden tab asks nothing, and asks at once when it is shown again', async () => {
  const load = vi.fn(() => Promise.resolve(1));
  render(<Probe load={load} />);
  await pass(0);
  expect(load).toHaveBeenCalledTimes(1);

  show('hidden');
  await pass(10 * POLL_MS);
  expect(load).toHaveBeenCalledTimes(1);

  show('visible');
  await pass(0);
  expect(load).toHaveBeenCalledTimes(2);
  await pass(POLL_MS);
  expect(load).toHaveBeenCalledTimes(3);
});

test('a tab that opens hidden waits until it is seen', async () => {
  vi.spyOn(document, 'visibilityState', 'get').mockReturnValue('hidden');
  const load = vi.fn(() => Promise.resolve(1));
  render(<Probe load={load} />);
  await pass(POLL_MS);
  expect(load).not.toHaveBeenCalled();

  show('visible');
  await pass(0);
  expect(screen.getByText('data 1, fine')).toBeInTheDocument();
});

test('a failed poll keeps the last answer and says it failed; the next good one clears it', async () => {
  const load = vi
    .fn<() => Promise<number>>()
    .mockResolvedValueOnce(1)
    .mockRejectedValueOnce('offline')
    .mockResolvedValueOnce(3);
  render(<Probe load={load} />);
  await pass(0);
  expect(screen.getByText('data 1, fine')).toBeInTheDocument();

  await pass(POLL_MS);
  expect(screen.getByText('data 1, failed offline')).toBeInTheDocument();

  await pass(POLL_MS);
  expect(screen.getByText('data 3, fine')).toBeInTheDocument();
});

test('a first request that fails has no data', async () => {
  render(<Probe load={() => Promise.reject(new Error('down'))} />);
  await pass(0);
  expect(screen.getByText('data null, failed Error: down')).toBeInTheDocument();
});

test('a tick is skipped while a request is still out, never a second request beside it', async () => {
  const answers: ((value: number) => void)[] = [];
  const load = vi.fn(
    () =>
      new Promise<number>((resolve) => {
        answers.push(resolve);
      }),
  );
  render(<Probe load={load} />);
  await pass(5 * POLL_MS);
  expect(load).toHaveBeenCalledTimes(1);

  // The slow answer is listened to, not discarded for a newer request.
  answers[0]?.(1);
  await pass(0);
  expect(screen.getByText('data 1, fine')).toBeInTheDocument();

  // And the next tick asks again.
  await pass(POLL_MS);
  expect(load).toHaveBeenCalledTimes(2);
});

test('a request that fails late is heard too, and the tick after it asks again', async () => {
  const failures: ((reason: unknown) => void)[] = [];
  const load = vi.fn(
    () =>
      new Promise<number>((_, reject) => {
        failures.push(reject);
      }),
  );
  render(<Probe load={load} />);
  await pass(2 * POLL_MS);
  expect(load).toHaveBeenCalledTimes(1);

  failures[0]?.('timed out');
  await pass(0);
  expect(screen.getByText('data null, failed timed out')).toBeInTheDocument();
  await pass(POLL_MS);
  expect(load).toHaveBeenCalledTimes(2);
});

test('showing the tab again does not start a second request beside one still out', async () => {
  const load = vi.fn(() => new Promise<number>(() => null));
  render(<Probe load={load} />);
  show('hidden');
  show('visible');
  await pass(POLL_MS);
  expect(load).toHaveBeenCalledTimes(1);
});

test('after the view has gone, nothing is asked and a late answer or failure is dropped', async () => {
  const settle: { resolve: (value: number) => void; reject: (reason: unknown) => void }[] = [];
  const load = vi.fn(
    () =>
      new Promise<number>((resolve, reject) => {
        settle.push({ resolve, reject });
      }),
  );
  const first = render(<Probe load={load} />);
  first.unmount();
  settle[0]?.resolve(1);
  const second = render(<Probe load={load} />);
  second.unmount();
  settle[1]?.reject(new Error('late'));

  await pass(10 * POLL_MS);
  expect(load).toHaveBeenCalledTimes(2);
});

test('the clock ticks every five seconds, not every second, and stops with the view', async () => {
  vi.setSystemTime(new Date('2026-01-01T12:00:00Z'));
  const start = Date.now();
  const { unmount } = render(<Clock />);
  expect(screen.getByText(String(start))).toBeInTheDocument();
  await pass(4999);
  expect(screen.getByText(String(start))).toBeInTheDocument();
  await pass(1);
  expect(screen.getByText(String(start + 5000))).toBeInTheDocument();
  await pass(10_000);
  expect(screen.getByText(String(start + 15_000))).toBeInTheDocument();
  unmount();
  expect(vi.getTimerCount()).toBe(0);
});
