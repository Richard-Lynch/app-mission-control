// The read-only check itself: it must fail for a control that sends something, by whatever way,
// or the tests that lean on it (OverviewView, WorkstreamView, Shell) prove nothing.
import { render, screen } from '@testing-library/react';
import { useEffect, useState } from 'react';
import { expect, test, vi } from 'vitest';

import { fakeWorkstreamsApi } from './fakeWorkstreamsApi.ts';
import { READS, TYPED, watchWrites } from './readOnly.ts';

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
  expect(await watch.pressEverything()).toEqual({ buttons: 2, filters: 0, links: 0 });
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
  expect(await watch.pressEverything()).toEqual({ buttons: 0, filters: 1, links: 0 });
  expect(chosen).toEqual(['a', 'b']);
  watch.expectOnlyReads();
});

test('a link, in-app or out, is clicked but not followed, and the address is put back', async () => {
  window.location.hash = '#/sessions';
  const clicked = vi.fn();
  const watch = watchWrites(fakeWorkstreamsApi());
  render(
    <>
      <a href="#/pulls" onClick={clicked}>
        Pull requests
      </a>
      <a
        href="#/milestones"
        onClick={() => {
          window.location.hash = '#/elsewhere';
        }}
      >
        Milestones
      </a>
      <a href="https://github.com/acme/rocket">Out</a>
    </>,
  );
  const opened = vi.spyOn(window, 'open');
  const page = window.location.href;
  expect(await watch.pressEverything()).toEqual({ buttons: 0, filters: 0, links: 3 });
  // The link out was clicked too, and nothing left the page or opened a window.
  expect(window.location.href).toBe(page);
  expect(opened).not.toHaveBeenCalled();
  expect(clicked).toHaveBeenCalledTimes(1);
  expect(window.location.hash).toBe('#/sessions');
  watch.expectOnlyReads();
  window.location.hash = '';
});

test('a link that posts when it is clicked fails it', async () => {
  const watch = watchWrites(fakeWorkstreamsApi());
  render(
    <a
      href="#/?owner=acme"
      onClick={() => {
        void fetch('/api/workstreams/scope', { method: 'POST' }).catch(() => null);
      }}
    >
      acme
    </a>,
  );
  await watch.pressEverything();
  expect(watch.expectOnlyReads).toThrow();
});

test('a link out that posts when it is clicked fails it', async () => {
  const watch = watchWrites(fakeWorkstreamsApi());
  render(
    <a
      className="out"
      href="https://github.com/acme/rocket/issues/1"
      rel="noreferrer"
      onClick={() => {
        void fetch('/api/workstreams/items/acme/rocket/1', { method: 'PUT' }).catch(() => null);
      }}
    >
      First flight
    </a>,
  );
  expect(await watch.pressEverything()).toEqual({ buttons: 0, filters: 0, links: 1 });
  expect(watch.expectOnlyReads).toThrow();
});

test('a link that only a press brings onto the page is clicked too', async () => {
  function Picks() {
    const [open, setOpen] = useState(false);
    return (
      <>
        <button
          type="button"
          onClick={() => {
            setOpen(!open);
          }}
        >
          Scope
        </button>
        {open && (
          <a
            href="#/?owner=acme"
            onClick={() => {
              navigator.sendBeacon('/api/workstreams/scope', 'acme');
            }}
          >
            acme
          </a>
        )}
      </>
    );
  }
  const watch = watchWrites(fakeWorkstreamsApi());
  render(<Picks />);
  expect(await watch.pressEverything()).toEqual({ buttons: 1, filters: 0, links: 1 });
  expect(watch.expectOnlyReads).toThrow();
});

/** A fold around a link that sends something when it is clicked. */
function FoldAroundAPostingLink({ startsOpen, name }: { startsOpen: boolean; name: string }) {
  const [open, setOpen] = useState(startsOpen);
  return (
    <>
      <button
        type="button"
        aria-expanded={open}
        onClick={() => {
          setOpen(!open);
        }}
      >
        {name}
      </button>
      {open && (
        <a
          href="#/sessions"
          onClick={() => {
            navigator.sendBeacon('/api/workstreams/sessions', name);
          }}
        >
          A session
        </a>
      )}
    </>
  );
}

test('a link inside a fold that starts open is clicked before a press shuts the fold', async () => {
  const watch = watchWrites(fakeWorkstreamsApi());
  render(<FoldAroundAPostingLink startsOpen name="Idle sessions" />);
  // Shut by the first press and open again after the second, where the link is a new element:
  // it is clicked in both.
  expect(await watch.pressEverything()).toEqual({ buttons: 1, filters: 0, links: 2 });
  expect(screen.getByRole('button', { name: 'Idle sessions' })).toHaveAttribute(
    'aria-expanded',
    'true',
  );
  expect(watch.expectOnlyReads).toThrow();
});

test('a link is clicked in a state that only lasts between two presses', async () => {
  function Outer() {
    const [open, setOpen] = useState(false);
    return (
      <>
        <button
          type="button"
          onClick={() => {
            setOpen(!open);
          }}
        >
          Outer
        </button>
        {open && <FoldAroundAPostingLink startsOpen name="Inner" />}
      </>
    );
  }
  const watch = watchWrites(fakeWorkstreamsApi());
  render(<Outer />);
  // The inner fold starts open inside a shut one: its link is on the page only after the outer
  // button's first press and before the inner button's.
  expect(await watch.pressEverything()).toMatchObject({ buttons: 2, links: 1 });
  expect(watch.expectOnlyReads).toThrow();
});

test('a link that only a choice of a select brings onto the page is clicked too', async () => {
  function Filtered() {
    const [state, setState] = useState('any');
    return (
      <>
        <select
          aria-label="State"
          value={state}
          onChange={(event) => {
            setState(event.target.value);
          }}
        >
          <option value="any">Any</option>
          <option value="none">None</option>
        </select>
        {state === 'none' && (
          <a
            href="#/sessions"
            onClick={() => {
              void fetch('/api/workstreams/sessions', { method: 'PUT' }).catch(() => null);
            }}
          >
            Show every session
          </a>
        )}
      </>
    );
  }
  const watch = watchWrites(fakeWorkstreamsApi());
  render(<Filtered />);
  expect(await watch.pressEverything()).toEqual({ buttons: 0, filters: 1, links: 1 });
  expect(watch.expectOnlyReads).toThrow();
});

test('a link that only two choices together bring onto the page is clicked too', async () => {
  function Filtered() {
    const [state, setState] = useState('any');
    const [account, setAccount] = useState('');
    return (
      <>
        <select
          aria-label="State"
          value={state}
          onChange={(event) => {
            setState(event.target.value);
          }}
        >
          <option value="any">Any</option>
          <option value="busy">Busy</option>
          <option value="idle">Idle</option>
        </select>
        <select
          aria-label="Account"
          value={account}
          onChange={(event) => {
            setAccount(event.target.value);
          }}
        >
          <option value="">Any account</option>
          <option value="crew">crew</option>
          <option value="ground">ground</option>
        </select>
        {state === 'busy' && account === 'crew' && (
          <>
            <a
              href="#/sessions"
              onClick={() => {
                navigator.sendBeacon('/api/workstreams/sessions', 'all');
              }}
            >
              Show every session
            </a>
            <button type="button">Why</button>
          </>
        )}
      </>
    );
  }
  const watch = watchWrites(fakeWorkstreamsApi());
  render(<Filtered />);
  // The button that the two choices bring with the link is pressed as well.
  expect(await watch.pressEverything()).toEqual({ buttons: 1, filters: 2, links: 1 });
  expect(watch.expectOnlyReads).toThrow();
});

test('the view is let follow the address after a choice, and the address ends where it began', async () => {
  window.location.hash = '#/sessions';
  function Addressed() {
    const [hash, setHash] = useState(window.location.hash);
    useEffect(() => {
      const heard = () => {
        setHash(window.location.hash);
      };
      window.addEventListener('hashchange', heard);
      return () => {
        window.removeEventListener('hashchange', heard);
      };
    }, []);
    return (
      <>
        <select
          aria-label="State"
          value={hash.endsWith('busy') ? 'busy' : 'any'}
          onChange={(event) => {
            window.location.hash = `#/sessions?state=${event.target.value}`;
          }}
        >
          <option value="any">Any</option>
          <option value="busy">Busy</option>
        </select>
        {hash.endsWith('busy') && (
          <a
            href="#/sessions"
            onClick={() => {
              navigator.sendBeacon('/api/workstreams/sessions', 'all');
            }}
          >
            Show every session
          </a>
        )}
      </>
    );
  }
  const watch = watchWrites(fakeWorkstreamsApi());
  render(<Addressed />);
  expect(await watch.pressEverything()).toEqual({ buttons: 0, filters: 1, links: 1 });
  expect(window.location.hash).toBe('#/sessions');
  expect(screen.queryByRole('link')).toBeNull();
  expect(watch.expectOnlyReads).toThrow();
  window.location.hash = '';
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

/** Three selects and a search box that send something when `posts` says so of their values. */
function ManyFilters({
  posts,
}: {
  posts: (chosen: { repo: string; state: string; checks: string; text: string }) => boolean;
}) {
  const [chosen, setChosen] = useState({ repo: '', state: '', checks: '', text: '' });
  const change = (name: keyof typeof chosen, value: string) => {
    const next = { ...chosen, [name]: value };
    setChosen(next);
    if (posts(next)) {
      navigator.sendBeacon('/api/workstreams/pulls', JSON.stringify(next));
    }
  };
  const select = (name: 'repo' | 'state' | 'checks', options: readonly string[]) => (
    <select
      aria-label={name}
      value={chosen[name]}
      onChange={(event) => {
        change(name, event.target.value);
      }}
    >
      <option value="">Any</option>
      {options.map((option) => (
        <option key={option}>{option}</option>
      ))}
    </select>
  );
  return (
    <>
      {select('repo', ['acme/rocket', 'acme/launchpad'])}
      {select('state', ['open', 'merged'])}
      {select('checks', ['passing', 'failing'])}
      <input
        type="search"
        aria-label="Title"
        value={chosen.text}
        onChange={(event) => {
          change('text', event.target.value);
        }}
      />
    </>
  );
}

test('selects and search boxes are counted together, and every text is typed', async () => {
  const typed: string[] = [];
  const watch = watchWrites(fakeWorkstreamsApi());
  render(
    <>
      <select aria-label="State" defaultValue="a">
        <option value="a">A</option>
        <option value="b">B</option>
      </select>
      <input
        type="search"
        aria-label="Title"
        onChange={(event) => {
          typed.push(event.target.value);
        }}
      />
    </>,
  );
  expect(await watch.pressEverything()).toEqual({ buttons: 0, filters: 2, links: 0 });
  // Once with the select as it was left, and once under each of its two options. A text that is
  // already in the box is no change: the last of `TYPED` leaves it empty, so the next round's
  // first text is one.
  expect(typed.filter((value) => value !== '')).toEqual(
    [0, 1, 2].flatMap(() => TYPED.filter((value) => value !== '')),
  );
  watch.expectOnlyReads();
});

test('three selects and a search box that send nothing pass, and are counted', async () => {
  const watch = watchWrites(fakeWorkstreamsApi());
  render(<ManyFilters posts={() => false} />);
  expect(await watch.pressEverything()).toEqual({ buttons: 0, filters: 4, links: 0 });
  watch.expectOnlyReads();
});

test('a search box that posts when it is typed in fails it', async () => {
  const watch = watchWrites(fakeWorkstreamsApi());
  render(<ManyFilters posts={({ text }) => text === 'no such row anywhere'} />);
  await watch.pressEverything();
  expect(watch.expectOnlyReads).toThrow();
});

test('with three selects, a post behind a pair of choices fails it', async () => {
  const watch = watchWrites(fakeWorkstreamsApi());
  render(
    <ManyFilters posts={({ repo, checks }) => repo === 'acme/launchpad' && checks === 'failing'} />,
  );
  await watch.pressEverything();
  expect(watch.expectOnlyReads).toThrow();
});

test('a post behind a text and one choice together fails it', async () => {
  const watch = watchWrites(fakeWorkstreamsApi());
  render(<ManyFilters posts={({ state, text }) => state === 'merged' && text === 'a'} />);
  await watch.pressEverything();
  expect(watch.expectOnlyReads).toThrow();
});

test('what it says it does not reach: with three selects, a post behind all three', async () => {
  const watch = watchWrites(fakeWorkstreamsApi());
  render(
    <ManyFilters
      posts={({ repo, state, checks }) =>
        repo === 'acme/launchpad' && state === 'merged' && checks === 'failing'
      }
    />,
  );
  await watch.pressEverything();
  // Not caught, as the helper's own words say: a view with more than two selects needs a test
  // of its own for anything three filters deep.
  watch.expectOnlyReads();
});
