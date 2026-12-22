// Seeded by template-core: this file is yours.
import { act, render, screen } from '@testing-library/react';
import { expect, test, vi } from 'vitest';

import { App } from './App.tsx';
import { sortModules } from './common/module.ts';

test('the app is the workstreams module: its header, navigation and main', () => {
  // The module's own http adapter: the request stays open, so this is the loading state.
  vi.stubGlobal(
    'fetch',
    vi.fn<typeof fetch>(() => new Promise(() => null)),
  );
  render(<App />);
  expect(screen.getByRole('banner')).toHaveTextContent('Mission control');
  expect(screen.getByRole('navigation', { name: 'Views' })).toBeInTheDocument();
  expect(screen.getByRole('main')).toHaveTextContent('Loading the overview…');
  // A GET with nothing but the accept header, and the signal that bounds it.
  expect(fetch).toHaveBeenCalledOnce();
  const [url, init] = vi.mocked(fetch).mock.calls[0] ?? [];
  expect(url).toBe('/api/workstreams/overview');
  expect(init?.headers).toEqual({ accept: 'application/json' });
  expect(init).not.toHaveProperty('method');
  expect(init?.signal).toBeInstanceOf(AbortSignal);
});

test('a load that never settles: the app stops waiting and says the server is unreachable', async () => {
  vi.useFakeTimers();
  try {
    vi.stubGlobal(
      'fetch',
      vi.fn<typeof fetch>(() => new Promise(() => null)),
    );
    render(<App />);
    await act(async () => {
      await vi.advanceTimersByTimeAsync(19_999);
    });
    expect(screen.getByRole('main')).toHaveTextContent('Loading the overview…');
    expect(screen.queryByRole('alert')).toBeNull();

    await act(async () => {
      await vi.advanceTimersByTimeAsync(1);
    });
    const alert = screen.getByRole('alert');
    expect(alert).toHaveTextContent('Could not load the overview');
    expect(alert).toHaveTextContent('The server could not be reached.');
    expect(screen.queryByRole('status')).toBeNull();

    // The next tick asks again: one request at a time, each bounded.
    await act(async () => {
      await vi.advanceTimersByTimeAsync(10_000);
    });
    expect(fetch).toHaveBeenCalledTimes(2);
  } finally {
    vi.useRealTimers();
  }
});

test('a module is rendered as it is, with nothing around it', () => {
  const { container } = render(
    <App modules={[{ title: 'Notes', Component: () => <p>no notes yet</p> }]} />,
  );
  expect(container.innerHTML).toBe('<p>no notes yet</p>');
});

test('a body that never ends does not block polling: it fails within the bound and the next tick asks again', async () => {
  vi.useFakeTimers();
  try {
    // Headers at once, then a body that starts and never ends.
    const stalled = () =>
      new Response(
        new ReadableStream<Uint8Array>({
          start(controller) {
            controller.enqueue(new TextEncoder().encode('{"freshness":'));
          },
        }),
      );
    vi.stubGlobal(
      'fetch',
      vi.fn<typeof fetch>(() => Promise.resolve(stalled())),
    );
    render(<App />);
    await act(async () => {
      await vi.advanceTimersByTimeAsync(19_999);
    });
    expect(screen.getByRole('main')).toHaveTextContent('Loading the overview…');

    await act(async () => {
      await vi.advanceTimersByTimeAsync(1);
    });
    expect(screen.getByRole('alert')).toHaveTextContent('The server could not be reached.');
    expect(vi.mocked(fetch).mock.calls[0]?.[1]?.signal?.aborted).toBe(true);
    expect(fetch).toHaveBeenCalledTimes(1);

    // The request has settled, so the tick at 30 s is not skipped.
    await act(async () => {
      await vi.advanceTimersByTimeAsync(10_000);
    });
    expect(fetch).toHaveBeenCalledTimes(2);
  } finally {
    vi.useRealTimers();
  }
});

test('modules are ordered by title', () => {
  const module = (title: string) => ({ default: { title, Component: () => null } });
  const titles = sortModules({ b: module('Beta'), a: module('Alpha') }).map(({ title }) => title);
  expect(titles).toEqual(['Alpha', 'Beta']);
});
