// The read-only check itself: it must fail for a control that sends something, by whatever way,
// or the tests that lean on it (OverviewView, WorkstreamView, Shell) prove nothing.
import { render, screen } from '@testing-library/react';
import { useState } from 'react';
import { expect, test } from 'vitest';

import { fakeWorkstreamsApi } from './fakeWorkstreamsApi.ts';
import { READS, watchWrites } from './readOnly.ts';

/** A port with one method more than v1 has: a write. */
function withNudge() {
  return { ...fakeWorkstreamsApi(), nudge: () => Promise.resolve('nudged'), label: 'fake' };
}

test('the reads are the port as it is in v1', () => {
  expect([...READS].sort()).toEqual(Object.keys(fakeWorkstreamsApi()).sort());
});

test('a button that only shows or hides something passes, and is counted', async () => {
  function Fold() {
    const [open, setOpen] = useState(false);
    return (
      <>
        <button
          type="button"
          onClick={() => {
            setOpen(!open);
          }}
        >
          Fold
        </button>
        {open && <button type="button">Inside</button>}
      </>
    );
  }
  const watch = watchWrites(fakeWorkstreamsApi());
  render(<Fold />);
  await watch.api.overview();
  // The one on the page and the one it brings onto it.
  expect(await watch.pressEverything()).toBe(2);
  // Each was pressed twice: the fold is shut again.
  expect(screen.queryByRole('button', { name: 'Inside' })).toBeNull();
  watch.expectOnlyReads();
});

test('a select is counted, and every option of it is chosen', async () => {
  const chosen: string[] = [];
  const watch = watchWrites(fakeWorkstreamsApi());
  render(
    <select
      aria-label="State"
      defaultValue="a"
      onChange={(event) => {
        chosen.push(event.target.value);
      }}
    >
      <option value="a">A</option>
      <option value="b">B</option>
    </select>,
  );
  expect(await watch.pressEverything()).toBe(1);
  expect(chosen).toEqual(['a', 'b']);
  watch.expectOnlyReads();
});

test('a button that posts with fetch fails it', async () => {
  const watch = watchWrites(fakeWorkstreamsApi());
  render(
    <button
      type="button"
      onClick={() => {
        void fetch('/api/workstreams/items/acme/rocket/1/nudge', { method: 'POST' }).catch(
          () => null,
        );
      }}
    >
      Nudge
    </button>,
  );
  watch.expectOnlyReads();
  await watch.pressEverything();
  expect(watch.expectOnlyReads).toThrow();
});

test('a button that calls a method the port does not have in v1 fails it', async () => {
  const watch = watchWrites(withNudge());
  render(
    <button
      type="button"
      onClick={() => {
        void watch.api.nudge();
      }}
    >
      Nudge
    </button>,
  );
  await watch.pressEverything();
  expect(watch.expectOnlyReads).toThrow();
  // What is not a method is handed on as it is.
  expect(watch.api.label).toBe('fake');
});

test('a button that posts with XMLHttpRequest fails it', async () => {
  const watch = watchWrites(fakeWorkstreamsApi());
  render(
    <button
      type="button"
      onClick={() => {
        new XMLHttpRequest().open('POST', '/api/snapshots/github');
      }}
    >
      Send
    </button>,
  );
  await watch.pressEverything();
  expect(watch.expectOnlyReads).toThrow();
});

test('a button that sends a beacon fails it', async () => {
  const watch = watchWrites(fakeWorkstreamsApi());
  render(
    <button
      type="button"
      onClick={() => {
        navigator.sendBeacon('/api/snapshots/github', '{}');
      }}
    >
      Send
    </button>,
  );
  await watch.pressEverything();
  expect(watch.expectOnlyReads).toThrow();
});

test('a button that submits a form fails it', async () => {
  const watch = watchWrites(fakeWorkstreamsApi());
  render(
    <form method="post" action="/api/snapshots/github">
      <button type="submit">Send</button>
    </form>,
  );
  await watch.pressEverything();
  expect(watch.expectOnlyReads).toThrow();
});
