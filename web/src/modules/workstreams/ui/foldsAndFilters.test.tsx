// W11 to W13: at a whole owner's volume every view opens on a readable first screen (long groups
// fold, the banner folds its errors), every list can be narrowed with filters, and both live in
// the address: a link, a reload and the 30 s refresh keep them.
import { act, cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { afterEach, describe, expect, test, vi } from 'vitest';

import { ASKED_OPEN_UP_TO, FOLD_FIRST, FOLD_OVER } from '../domain/filters.ts';
import type { Freshness, Milestone, Pull, SourceFreshness } from '../domain/schemas.ts';
import type { WorkstreamsApi } from '../ports/WorkstreamsApi.ts';
import { bigOverview } from '../test/bigOverview.ts';
import { exampleItem, examples, fakeWorkstreamsApi } from '../test/fakeWorkstreamsApi.ts';
import { watchWrites } from '../test/readOnly.ts';
import { ERRORS_FIRST } from './Frame.tsx';
import { Shell } from './Shell.tsx';

const current: SourceFreshness = {
  collected_at: '2026-01-01T12:00:00Z',
  age_s: 60,
  stale: false,
  stale_after_s: 900,
  complete: true,
  errors: [],
};
const healthy: Freshness = { github: current, sessions: current, system: null };

const ready = exampleItem(examples.pulls.pulls, 'acme/rocket#5');
const failing = exampleItem(examples.pulls.pulls, 'acme/launchpad#9');
const merged = exampleItem(examples.pulls.pulls, 'acme/rocket#6');

function numbered(count: number, first: number, pull: (n: number) => Pull): Pull[] {
  return Array.from({ length: count }, (_, index) => pull(first + index));
}

/**
 * Invented pull requests in the shape of a whole owner's: 20 ready to merge, 4 with failing
 * checks, 5 drafts, 12 merged and 4 closed, over three repos and three authors.
 */
const manyPulls: Pull[] = [
  ...numbered(20, 100, (n) => ({
    ...ready,
    ref: `acme/rocket#${String(n)}`,
    title: `Guidance change ${String(n)}`,
  })),
  ...numbered(4, 200, (n) => ({
    ...failing,
    ref: `acme/launchpad#${String(n)}`,
    title: `Gantry change ${String(n)}`,
  })),
  ...numbered(5, 300, (n) => ({
    ...ready,
    ref: `globex/orbit#${String(n)}`,
    title: `Orbit draft ${String(n)}`,
    author: 'renovate[bot]',
    draft: true,
    merge_state: 'draft' as const,
    review_decision: null,
    checks: { state: 'pending' as const, failing: [] },
  })),
  ...numbered(12, 400, (n) => ({
    ...merged,
    ref: `acme/rocket#${String(n)}`,
    title: `Landed change ${String(n)}`,
  })),
  ...numbered(4, 500, (n) => ({
    ...merged,
    ref: `globex/orbit#${String(n)}`,
    title: `Dropped idea ${String(n)}`,
    state: 'closed' as const,
    merged_at: null,
  })),
];

function pullsApi(pulls: Pull[] = manyPulls, freshness: Freshness = healthy): WorkstreamsApi {
  return fakeWorkstreamsApi({ pulls: () => Promise.resolve({ freshness, pulls }) });
}

async function open(hash: string, api: WorkstreamsApi) {
  window.location.hash = hash;
  const view = render(<Shell api={api} />);
  await screen.findByRole('region', { name: 'Data freshness' });
  return view;
}

function region(name: string) {
  return within(screen.getByRole('region', { name }));
}

function rowsOf(name: string): number {
  return screen.getByRole('region', { name }).querySelectorAll('.row').length;
}

function tally(): string {
  return document.querySelector('p.tally[role="status"]')?.textContent ?? '';
}

function choose(label: string, value: string) {
  fireEvent.change(screen.getByRole('combobox', { name: label }), { target: { value } });
}

const DONE = 'Merged or closed in the last 14 days';

afterEach(() => {
  vi.useRealTimers();
  window.location.hash = '';
});

describe('the pull requests view folds', () => {
  test('the groups are listed first, each with its count: what there is, before any row', async () => {
    await open('#/pulls', pullsApi());
    const summary = screen.getByRole('list', { name: 'Groups' });
    expect([...summary.children].map((item) => item.textContent)).toEqual([
      'Checks failing 4',
      'Ready to merge 20',
      'Drafts 5',
      `${DONE} 16`,
    ]);
    const firstRow = document.querySelector('.row');
    expect(
      firstRow !== null &&
        summary.compareDocumentPosition(firstRow) & Node.DOCUMENT_POSITION_FOLLOWING,
    ).toBeTruthy();
  });

  test('a group longer than the threshold opens folded: its count, its first rows, one control for the rest', async () => {
    await open('#/pulls', pullsApi());
    const group = region('Ready to merge');
    expect(group.getByRole('heading', { level: 2 })).toHaveTextContent('Ready to merge 20');
    expect(rowsOf('Ready to merge')).toBe(FOLD_FIRST);
    expect(group.getByRole('link', { name: 'Guidance change 100' })).toBeInTheDocument();
    const [button, ...others] = group.getAllByRole('button');
    expect(others).toEqual([]);
    // It says how many are folded away, and (to a screen reader) of what.
    expect(button).toHaveTextContent('Show 17 more in Ready to merge');
    expect(button).toHaveAttribute('aria-expanded', 'false');
    expect(button).toHaveAttribute('type', 'button');

    fireEvent.click(group.getByRole('button'));
    expect(rowsOf('Ready to merge')).toBe(20);
    // Shown in full, the way back is above the rows as well as under them.
    const list = screen.getByRole('region', { name: 'Ready to merge' }).querySelector('ul.rows');
    const [above, below, ...more] = group.getAllByRole('button');
    expect(more).toEqual([]);
    for (const control of [above, below]) {
      expect(control).toHaveTextContent('Show the first 3 only in Ready to merge');
      expect(control).toHaveAttribute('aria-expanded', 'true');
      // The button names the list it lengthens.
      expect(control).toHaveAttribute('aria-controls', list?.id);
    }
    expect(above?.compareDocumentPosition(list ?? above)).toBe(Node.DOCUMENT_POSITION_FOLLOWING);
    expect(below?.compareDocumentPosition(list ?? below)).toBe(Node.DOCUMENT_POSITION_PRECEDING);

    fireEvent.click(group.getAllByRole('button')[1] ?? list ?? document.body);
    expect(rowsOf('Ready to merge')).toBe(FOLD_FIRST);
  });

  test.each([
    // The button, where the group's section starts on the screen, and whether that moves it.
    ['under the rows, the heading far above the screen', 1, -154000, true],
    ['above the rows, the heading just out of sight', 0, -1, true],
    ['above the rows, the heading in view', 0, 0, false],
  ])(
    'folding a long group back from the button %s keeps the reader at the group',
    async (_where, which, top, moves) => {
      const scrolled = vi.fn();
      // jsdom lays nothing out, and has no scrollIntoView: one is put there to see the call,
      // and the group's section is given a place on the screen.
      Object.defineProperty(Element.prototype, 'scrollIntoView', {
        value: scrolled,
        configurable: true,
      });
      const placed = vi
        .spyOn(Element.prototype, 'getBoundingClientRect')
        .mockImplementation(() => new DOMRect(0, top, 360, 900));
      try {
        await open('#/pulls?open=done', pullsApi());
        expect(rowsOf(DONE)).toBe(16);
        const pressed = region(DONE).getAllByRole('button')[which];
        pressed?.focus();
        fireEvent.click(pressed ?? document.body);
        expect(rowsOf(DONE)).toBe(FOLD_FIRST);
        // Focus is on the group's one button: not on the document, and not on a button that
        // is gone. A group that now starts above the screen is brought to the top of it,
        // heading and all; one whose heading is in view is left where it is.
        const [left, ...others] = region(DONE).getAllByRole('button');
        expect(others).toEqual([]);
        expect(left).toHaveTextContent('Show 13 more');
        expect(left).toHaveFocus();
        const section = screen.getByRole('region', { name: DONE });
        expect(scrolled.mock.contexts.filter((moved) => moved === section)).toHaveLength(
          moves ? 1 : 0,
        );
        if (moves) {
          expect(scrolled.mock.contexts[0]).toBe(section);
          expect(scrolled).toHaveBeenNthCalledWith(1, { block: 'start' });
        }
        // Last, the button with focus is brought onto the screen if it is not there: where
        // three rows are taller than a phone, focus is never left below the screen's foot.
        expect(scrolled).toHaveBeenCalledTimes(moves ? 2 : 1);
        expect(scrolled.mock.contexts.at(-1)).toBe(left?.parentElement);
        expect(scrolled).toHaveBeenLastCalledWith({ block: 'nearest' });
        // Opening it scrolls nothing: the rows grow downwards from where the reader is.
        scrolled.mockClear();
        fireEvent.click(left ?? document.body);
        expect(scrolled).not.toHaveBeenCalled();
      } finally {
        placed.mockRestore();
        Reflect.deleteProperty(Element.prototype, 'scrollIntoView');
      }
    },
  );

  test('a group at the threshold or under it is whole, with nothing to press', async () => {
    await open('#/pulls', pullsApi());
    expect(FOLD_OVER).toBe(5);
    expect(rowsOf('Checks failing')).toBe(4);
    expect(rowsOf('Drafts')).toBe(5);
    expect(region('Checks failing').queryByRole('button')).toBeNull();
    expect(region('Drafts').queryByRole('button')).toBeNull();
  });

  test('what is merged or closed always opens folded, however short', async () => {
    const few = [...manyPulls.slice(0, 2), ...manyPulls.slice(29, 33)];
    await open('#/pulls', pullsApi(few));
    // Four of them: under the threshold, and folded all the same.
    expect(region(DONE).getByRole('heading', { level: 2 })).toHaveTextContent(`${DONE} 4`);
    expect(rowsOf(DONE)).toBe(FOLD_FIRST);
    expect(region(DONE).getByRole('button')).toHaveTextContent(`Show 1 more in ${DONE}`);
  });

  test('with no more than the first rows there is nothing to fold', async () => {
    await open('#/pulls', pullsApi(manyPulls.slice(29, 32)));
    expect(rowsOf(DONE)).toBe(3);
    expect(screen.queryByRole('button')).toBeNull();
  });

  test('900 merged pull requests are three rows and one line', async () => {
    const landed = numbered(900, 1000, (n) => ({
      ...merged,
      ref: `acme/rocket#${String(n)}`,
      title: `Landed change ${String(n)}`,
    }));
    await open('#/pulls', pullsApi([...manyPulls.slice(0, 2), ...landed]));
    expect(document.querySelectorAll('.row')).toHaveLength(2 + FOLD_FIRST);
    expect(region(DONE).getByRole('button')).toHaveTextContent('Show 897 more');
  });
});

describe('fold state lives in the address', () => {
  test('a press is written to the address, and the address alone opens the same folds', async () => {
    const first = await open('#/pulls', pullsApi());
    fireEvent.click(region('Ready to merge').getByRole('button'));
    fireEvent.click(region(DONE).getByRole('button'));
    expect(window.location.hash).toBe('#/pulls?open=ready&open=done');

    // A reload, or the link sent to someone: the app starts from nothing but the address.
    first.unmount();
    await open(window.location.hash, pullsApi());
    expect(rowsOf('Ready to merge')).toBe(20);
    expect(rowsOf(DONE)).toBe(16);

    fireEvent.click(region(DONE).getAllByRole('button')[0] ?? document.body);
    expect(window.location.hash).toBe('#/pulls?open=ready&shut=done');
    expect(rowsOf(DONE)).toBe(FOLD_FIRST);
  });

  test('the address can shut a group that would start whole', async () => {
    await open('#/pulls?shut=draft', pullsApi());
    expect(rowsOf('Drafts')).toBe(FOLD_FIRST);
    const more = region('Drafts').getByRole('button', { name: /Show 2 more/ });
    more.focus();
    fireEvent.click(more);
    expect(rowsOf('Drafts')).toBe(5);
    expect(window.location.hash).toBe('#/pulls?open=draft');
    // A group of five has nothing to fold by itself, but the address names this one: the
    // button that was pressed stays and folds the group back.
    expect(more).toBeInTheDocument();
    expect(more).toHaveTextContent('Show the first 3 only in Drafts');
    // It is under all the rows now. Focus is on the same button above them, so the next Tab
    // goes into the rows from the top and not past the group.
    const [above, below] = region('Drafts').getAllByRole('button');
    expect(below).toBe(more);
    expect(above).toHaveFocus();
    expect(above?.compareDocumentPosition(more)).toBe(Node.DOCUMENT_POSITION_FOLLOWING);
    fireEvent.click(more);
    expect(region('Drafts').getByRole('button')).toHaveFocus();
    expect(rowsOf('Drafts')).toBe(FOLD_FIRST);
    expect(window.location.hash).toBe('#/pulls?shut=draft');
  });

  test('a press on a fold and a choice of a filter are each one step of history: back undoes them', async () => {
    const errors = Array.from({ length: 8 }, (_, index) => ({
      target: `acme/service-${String(index)}`,
      message: 'HTTP 502 from GitHub',
    }));
    await open(
      '#/pulls',
      pullsApi(manyPulls, { ...healthy, github: { ...current, complete: false, errors } }),
    );
    const steps = window.history.length;
    fireEvent.click(region('Ready to merge').getByRole('button'));
    expect(window.history.length).toBe(steps + 1);
    choose('Checks', 'failing');
    expect(window.history.length).toBe(steps + 2);
    fireEvent.click(screen.getByRole('button', { name: /what GitHub could not read/ }));
    expect(window.history.length).toBe(steps + 3);
  });

  test('the 30 s refresh keeps the folds and the filters', async () => {
    vi.useFakeTimers();
    const pulls = vi
      .fn<WorkstreamsApi['pulls']>()
      .mockResolvedValueOnce({ freshness: healthy, pulls: manyPulls })
      .mockResolvedValue({ freshness: healthy, pulls: manyPulls.slice(1) });
    window.location.hash = '#/pulls?repo=acme%2Frocket&open=ready';
    render(<Shell api={fakeWorkstreamsApi({ pulls })} />);
    const pass = async (ms: number) => {
      await act(async () => {
        await vi.advanceTimersByTimeAsync(ms);
      });
    };
    await pass(0);
    expect(rowsOf('Ready to merge')).toBe(20);
    expect(tally()).toContain('32 of 45 pull requests match');

    await pass(30_000);
    expect(pulls).toHaveBeenCalledTimes(2);
    // The new answer, one pull request shorter, under the same filter with the same group open.
    expect(rowsOf('Ready to merge')).toBe(19);
    expect(tally()).toContain('31 of 44 pull requests match');
    expect(screen.getByRole('combobox', { name: 'Repo' })).toHaveValue('acme/rocket');
    expect(window.location.hash).toBe('#/pulls?repo=acme%2Frocket&open=ready');
  });

  test('a group the reader has not pressed neither folds nor opens itself when a poll changes its size', async () => {
    vi.useFakeTimers();
    const drafts = manyPulls.filter((pull) => pull.draft);
    const more = numbered(3, 600, (n) => ({
      ...nthDraft(drafts),
      ref: `globex/orbit#${String(n)}`,
    }));
    const pulls = vi
      .fn<WorkstreamsApi['pulls']>()
      .mockResolvedValueOnce({ freshness: healthy, pulls: manyPulls })
      .mockResolvedValue({
        freshness: healthy,
        pulls: [...manyPulls.slice(0, 18), ...manyPulls.slice(20), ...more],
      });
    window.location.hash = '#/pulls';
    render(<Shell api={fakeWorkstreamsApi({ pulls })} />);
    const pass = async (ms: number) => {
      await act(async () => {
        await vi.advanceTimersByTimeAsync(ms);
      });
    };
    await pass(0);
    expect(rowsOf('Drafts')).toBe(5);
    expect(rowsOf('Ready to merge')).toBe(FOLD_FIRST);

    await pass(30_000);
    // Drafts went from five to eight under the reader: still whole, now with the way to fold it.
    expect(rowsOf('Drafts')).toBe(8);
    expect(region('Drafts').getAllByRole('button')[0]).toHaveTextContent('Show the first 3 only');
    // Ready to merge went from 20 to 18: still folded.
    expect(rowsOf('Ready to merge')).toBe(FOLD_FIRST);
    expect(window.location.hash).toBe('#/pulls');
  });

  test.each([
    '#/pulls?open=nothing&shut=&show=%00&open=',
    '#/pulls?open=ready&open=ready&shut=ready',
    '#/pulls?%%%=%&&&=',
    '#/pulls?state=sleeping&checks=green&review=&repo=acme&author=two+words&q=',
    '#/pulls?',
  ])('%j: what is unknown or malformed is ignored, without an error', async (hash) => {
    await open(hash, pullsApi());
    expect(screen.queryByRole('alert')).toBeNull();
    expect(tally()).toBe('45 pull requests');
    expect(screen.getByRole('list', { name: 'Groups' }).children).toHaveLength(4);
    for (const box of screen.getAllByRole('combobox')) {
      expect(box).toHaveValue('');
    }
  });
});

function nthDraft(drafts: readonly Pull[]): Pull {
  const [first] = drafts;
  if (first === undefined) {
    throw new Error('no draft among the invented pull requests');
  }
  return first;
}

describe('the pull requests view filters', () => {
  test('six filters: a select each for repo, state, author, checks and review, and a search box', async () => {
    await open('#/pulls', pullsApi());
    const filters = within(screen.getByRole('group', { name: 'Filters' }));
    expect(
      filters
        .getAllByRole('combobox')
        .map((box) => [
          box.closest('label')?.firstChild?.textContent,
          [...box.querySelectorAll('option')].map((option) => option.textContent),
        ]),
    ).toEqual([
      ['Repo', ['Any repo', 'acme/launchpad', 'acme/rocket', 'globex/orbit']],
      ['State', ['Any state', 'Open, not a draft', 'Draft', 'Merged', 'Closed, not merged']],
      ['Author', ['Any author', 'ada-example', 'grace-example', 'renovate[bot]']],
      ['Checks', ['Any checks', 'Passing', 'Failing', 'Running', 'No checks']],
      [
        'Review',
        ['Any review', 'Approved', 'Changes requested', 'Review required', 'No review decision'],
      ],
    ]);
    expect(filters.getByRole('searchbox', { name: 'Title or ref holds' })).toHaveValue('');
    // Nothing to submit: the box is in no form.
    expect(document.querySelector('form')).toBeNull();
  });

  test('a choice writes the address and narrows the list; the tally says how many of how many', async () => {
    await open('#/pulls', pullsApi());
    expect(tally()).toBe('45 pull requests');
    expect(screen.queryByRole('link', { name: 'Clear the filters' })).toBeNull();

    choose('Checks', 'failing');
    expect(window.location.hash).toBe('#/pulls?checks=failing');
    expect(tally()).toBe(
      '4 of 45 pull requests match the filters, which hide 41. Clear the filters',
    );
    expect(
      screen.getAllByRole('heading', { level: 2 }).map((heading) => heading.textContent),
    ).toEqual(['Checks failing 4']);
  });

  test('filters combine, and one control clears them all', async () => {
    await open('#/pulls', pullsApi());
    choose('Repo', 'globex/orbit');
    choose('State', 'closed');
    expect(window.location.hash).toBe('#/pulls?repo=globex%2Forbit&state=closed');
    expect(tally()).toContain('4 of 45 pull requests match the filters, which hide 41.');

    choose('Author', 'ada-example');
    fireEvent.change(screen.getByRole('searchbox'), { target: { value: 'idea 501' } });
    expect(window.location.hash).toBe(
      '#/pulls?repo=globex%2Forbit&state=closed&author=ada-example&q=idea+501',
    );
    expect(tally()).toContain('1 of 45 pull requests matches the filters, which hide 44.');
    expect(screen.getByRole('link', { name: 'Dropped idea 501' })).toBeInTheDocument();
    expect(screen.getByRole('searchbox')).toHaveValue('idea 501');

    const clear = screen.getByRole('link', { name: 'Clear the filters' });
    expect(clear).toHaveAttribute('href', '#/pulls');
    await act(async () => {
      window.location.hash = '#/pulls';
      window.dispatchEvent(new HashChangeEvent('hashchange'));
      await Promise.resolve();
    });
    expect(tally()).toBe('45 pull requests');
    expect(screen.getByRole('searchbox')).toHaveValue('');
  });

  test('a filtered view opens from its address alone, and again after a reload', async () => {
    const hash = '#/pulls?state=draft&author=renovate%5Bbot%5D&q=orbit';
    const first = await open(hash, pullsApi());
    expect(tally()).toContain('5 of 45 pull requests match');
    expect(screen.getByRole('combobox', { name: 'State' })).toHaveValue('draft');
    expect(screen.getByRole('combobox', { name: 'Author' })).toHaveValue('renovate[bot]');
    expect(screen.getByRole('searchbox')).toHaveValue('orbit');
    first.unmount();
    await open(window.location.hash, pullsApi());
    expect(window.location.hash).toBe(hash);
    expect(tally()).toContain('5 of 45 pull requests match');
  });

  test('typing does not move focus, and leaves one step of history however many keys', async () => {
    await open('#/pulls', pullsApi());
    const steps = window.history.length;
    const box = screen.getByRole('searchbox');
    box.focus();
    for (const typed of ['g', 'ga', 'gan']) {
      fireEvent.change(box, { target: { value: typed } });
    }
    expect(window.location.hash).toBe('#/pulls?q=gan');
    expect(window.history.length).toBe(steps);
    expect(screen.getByRole('searchbox')).toHaveFocus();
    expect(tally()).toContain('4 of 45 pull requests match');
  });

  test('another filter is another list: the groups the reader opened start by their size again', async () => {
    await open('#/pulls?open=ready', pullsApi());
    expect(rowsOf('Ready to merge')).toBe(20);
    choose('Repo', 'acme/rocket');
    expect(window.location.hash).toBe('#/pulls?repo=acme%2Frocket');
    expect(rowsOf('Ready to merge')).toBe(FOLD_FIRST);
  });

  test('a group that is whole under one filter starts by its size under another', async () => {
    // Four pull requests ready to merge by one author, twenty by another.
    const four = manyPulls.slice(0, 4).map((pull, index) => ({
      ...pull,
      ref: `acme/launchpad#${String(900 + index)}`,
      author: 'grace-example',
    }));
    await open('#/pulls?author=grace-example', pullsApi([...four, ...manyPulls]));
    // Four of them: whole, with nothing to press. (The four with failing checks are hers too.)
    expect(rowsOf('Ready to merge')).toBe(4);
    expect(region('Ready to merge').queryByRole('button')).toBeNull();

    choose('Author', 'ada-example');
    // Twenty now, and nobody pressed anything: folded to its first rows, not left whole.
    expect(region('Ready to merge').getByRole('heading', { level: 2 })).toHaveTextContent(
      'Ready to merge 20',
    );
    expect(rowsOf('Ready to merge')).toBe(FOLD_FIRST);
  });

  test('spaces alone are no search: they are not kept in the address, and nothing is filtered', async () => {
    await open('#/pulls?q=gantry', pullsApi());
    fireEvent.change(screen.getByRole('searchbox'), { target: { value: '   ' } });
    expect(window.location.hash).toBe('#/pulls');
    expect(screen.getByRole('searchbox')).toHaveValue('');
    expect(tally()).toBe('45 pull requests');
    // And from an address: read as no search.
    cleanup();
    await open('#/pulls?q=+++', pullsApi());
    expect(screen.getByRole('searchbox')).toHaveValue('');
    expect(screen.queryByRole('link', { name: 'Clear the filters' })).toBeNull();
  });

  test.each(['Clear the filters', 'Show every pull request'])(
    'following %j, which then leaves the page, puts focus on the first filter',
    async (name) => {
      await open('#/pulls?state=draft&checks=failing', pullsApi());
      const link = screen.getByRole('link', { name });
      link.focus();
      fireEvent.click(link);
      await act(async () => {
        window.location.hash = link.getAttribute('href') ?? '';
        window.dispatchEvent(new HashChangeEvent('hashchange'));
        await Promise.resolve();
      });
      expect(link).not.toBeInTheDocument();
      expect(screen.getByRole('combobox', { name: 'Repo' })).toHaveFocus();
    },
  );

  test.each([
    ['the back button, to the address without the filters', {}],
    ['a press that opens the link somewhere else, then the back button', { ctrlKey: true }],
  ])('%s moves focus nowhere', async (_what, press) => {
    await open('#/pulls?state=draft&checks=failing', pullsApi());
    const link = screen.getByRole('link', { name: 'Clear the filters' });
    if ('ctrlKey' in press) {
      fireEvent.click(link, press);
    }
    // The reader is far down the page, focus on nothing: the address changes under them.
    await act(async () => {
      window.location.hash = '#/pulls';
      window.dispatchEvent(new HashChangeEvent('hashchange'));
      await Promise.resolve();
    });
    expect(tally()).toBe('45 pull requests');
    expect(document.body).toHaveFocus();
  });

  test('a press on a clearing link counts for the one change of address that follows it', async () => {
    await open('#/pulls?state=draft&checks=failing', pullsApi());
    fireEvent.click(screen.getByRole('link', { name: 'Clear the filters' }));
    const to = async (hash: string) => {
      await act(async () => {
        window.location.hash = hash;
        window.dispatchEvent(new HashChangeEvent('hashchange'));
        await Promise.resolve();
      });
    };
    await to('#/pulls');
    const repo = screen.getByRole('combobox', { name: 'Repo' });
    expect(repo).toHaveFocus();
    repo.blur();
    await to('#/pulls?checks=failing');
    await to('#/pulls');
    expect(document.body).toHaveFocus();
  });

  test('a filter taken off by its own control leaves focus on that control', async () => {
    await open('#/pulls?checks=failing', pullsApi());
    const checks = screen.getByRole('combobox', { name: 'Checks' });
    checks.focus();
    choose('Checks', '');
    expect(window.location.hash).toBe('#/pulls');
    expect(checks).toHaveFocus();
  });

  test('with no pull requests at all, a filter in the address is not blamed for it', async () => {
    await open('#/pulls?state=merged&q=guidance', pullsApi([]));
    const empty = document.querySelector('.empty');
    expect(empty).toHaveTextContent(
      'No pull requests: none is open, and none was merged or closed in the last 14 days. Clear the filters',
    );
    expect(document.body).not.toHaveTextContent('matches these filters');
    expect(document.body).not.toHaveTextContent('hide');
    expect(screen.getByRole('link', { name: 'Clear the filters' })).toHaveAttribute(
      'href',
      '#/pulls',
    );
  });

  test('a filter that matches nothing says so, and says what is hidden', async () => {
    await open('#/pulls?state=draft&checks=failing', pullsApi());
    expect(tally()).toBe(
      '0 of 45 pull requests match the filters, which hide 45. Clear the filters',
    );
    const empty = document.querySelector('.empty');
    expect(empty).toHaveTextContent(
      'No pull request matches these filters: they hide all 45 pull requests. Show every pull request',
    );
    expect(screen.getByRole('link', { name: 'Show every pull request' })).toHaveAttribute(
      'href',
      '#/pulls',
    );
    expect(screen.queryByRole('list', { name: 'Groups' })).toBeNull();
    expect(document.querySelectorAll('.row')).toHaveLength(0);
  });

  test('one hidden row is said in the singular', async () => {
    await open('#/pulls?state=closed', pullsApi([ready]));
    expect(document.querySelector('.empty')).toHaveTextContent(
      'No pull request matches these filters: they hide the 1 pull request there is.',
    );
  });

  test('no match over a source that is not current carries the doubt every empty sentence does', async () => {
    const stale = { ...healthy, github: { ...current, stale: true } };
    await open('#/pulls?q=nothing+holds+this', pullsApi(manyPulls, stale));
    expect(document.querySelector('.empty')).toHaveTextContent(
      'No pull request matches these filters: they hide all 45 pull requests. But GitHub data is stale, so this may not be all.',
    );
  });

  test('a name from the address that no row has is shown as the filter in force', async () => {
    await open('#/pulls?repo=initech/depot', pullsApi());
    const repo = screen.getByRole('combobox', { name: 'Repo' });
    expect(repo).toHaveValue('initech/depot');
    expect(
      within(repo).getByRole('option', { name: 'initech/depot (no pull request has it)' }),
    ).toBeInTheDocument();
    expect(tally()).toContain('0 of 45 pull requests match');
  });

  test('with no pull requests at all there is nothing to filter, and the view says only that', async () => {
    await open('#/pulls', pullsApi([]));
    expect(screen.queryByRole('group', { name: 'Filters' })).toBeNull();
    expect(document.querySelector('.empty')).toHaveTextContent('No pull requests: none is open');
  });
});

describe('the milestones view filters', () => {
  const first = exampleItem(examples.milestones.milestones, 'acme/rocket/milestone/1');
  const milestones: Milestone[] = [
    first,
    { ...first, number: 2, title: 'Second flight', state: 'closed' },
    { ...first, repo: 'acme/launchpad', number: 1, title: 'Pad refit' },
  ];
  const api = () =>
    fakeWorkstreamsApi({
      milestones: () => Promise.resolve({ freshness: healthy, milestones }),
    });

  test('by repo and by open or closed, together, from the controls and from the address', async () => {
    await open('#/milestones', api());
    expect(tally()).toBe('3 milestones');
    expect(
      screen
        .getAllByRole('combobox')
        .map((box) => [
          box.closest('label')?.firstChild?.textContent,
          [...box.querySelectorAll('option')].map((option) => option.textContent),
        ]),
    ).toEqual([
      ['Repo', ['Any repo', 'acme/launchpad', 'acme/rocket']],
      ['State', ['Open or closed', 'Open', 'Closed']],
    ]);

    choose('Repo', 'acme/rocket');
    expect(window.location.hash).toBe('#/milestones?repo=acme%2Frocket');
    expect(tally()).toBe('2 of 3 milestones match the filters, which hide 1. Clear the filters');
    choose('State', 'closed');
    expect(window.location.hash).toBe('#/milestones?repo=acme%2Frocket&state=closed');
    expect(tally()).toContain('1 of 3 milestones matches');
    expect(screen.getByRole('link', { name: 'Second flight' })).toBeInTheDocument();
    expect(screen.queryByRole('link', { name: 'First flight' })).toBeNull();
  });

  test('a filtered view survives a reload, and junk in the address is ignored', async () => {
    const view = await open('#/milestones?state=open&repo=acme/launchpad', api());
    expect(tally()).toContain('1 of 3 milestones matches');
    view.unmount();
    await open('#/milestones?state=merged&repo=launchpad&open=x', api());
    expect(tally()).toBe('3 milestones');
    expect(screen.queryByRole('alert')).toBeNull();
  });

  test('with no milestones at all, a filter in the address is not blamed for it', async () => {
    await open(
      '#/milestones?state=closed',
      fakeWorkstreamsApi({
        milestones: () => Promise.resolve({ freshness: healthy, milestones: [] }),
      }),
    );
    expect(document.querySelector('.empty')).toHaveTextContent('No milestones. Clear the filters');
    expect(document.body).not.toHaveTextContent('matches these filters');
    expect(screen.getByRole('link', { name: 'Clear the filters' })).toHaveAttribute(
      'href',
      '#/milestones',
    );
  });

  test('no match says so, says what is hidden, and offers the way back', async () => {
    await open('#/milestones?repo=acme/launchpad&state=closed', api());
    expect(document.querySelector('.empty')).toHaveTextContent(
      'No milestone matches these filters: they hide all 3 milestones. Show every milestone',
    );
    expect(screen.getByRole('link', { name: 'Show every milestone' })).toHaveAttribute(
      'href',
      '#/milestones',
    );
  });
});

describe("the overview's attention list", () => {
  const api = () => fakeWorkstreamsApi({ overview: () => Promise.resolve(bigOverview) });

  function attentionRows(): number {
    return document.querySelectorAll('.attention .row').length;
  }

  test('what needs the reader is grouped per rule, a long group folded behind its count', async () => {
    await open('#/', api());
    const needs = within(screen.getByRole('list', { name: 'Needs you' }));
    expect(needs.getAllByRole('heading', { level: 4 }).map((h) => h.textContent)).toEqual([
      'No fresh data 1',
      'Checks failing 40',
      'Ready to merge 30',
      'Waiting on you 29',
    ]);
    expect(
      needs
        .getAllByRole('button')
        .map((button) => [button.textContent, button.getAttribute('aria-expanded')]),
    ).toEqual([
      ['No fresh data 1', 'true'],
      ['Checks failing 40', 'false'],
      ['Ready to merge 30', 'false'],
      ['Waiting on you 29', 'false'],
    ]);
    // 100 that need the reader are four lines and one row; with the one short group of what is
    // worth a look, two rows, where there were 101.
    expect(attentionRows()).toBe(2);

    fireEvent.click(needs.getByRole('button', { name: /Checks failing/ }));
    expect(window.location.hash).toBe('#/?open=pr-failing');
    expect(
      within(needs.getByRole('list', { name: 'Checks failing' })).getAllByRole('listitem'),
    ).toHaveLength(40);
  });

  test('filtered by rule, from the control: the address, the tally, and the way back', async () => {
    await open('#/', api());
    const attention = region('Attention');
    expect(
      [...attention.getByRole('combobox', { name: 'Rule' }).querySelectorAll('option')].map(
        (option) => option.textContent,
      ),
    ).toEqual([
      'Any rule',
      'No fresh data',
      'Partial data',
      'Checks failing',
      'Ready to merge',
      'Waiting on you',
      'Session failed',
      'Ready to start',
      'In no workstream',
    ]);
    choose('Rule', 'pr-ready');
    expect(window.location.hash).toBe('#/?rule=pr-ready');
    expect(attention.getByRole('status')).toHaveTextContent(
      'Showing 30 of 1200 items, under the rule Ready to merge. Show everything',
    );
    expect(attention.getByRole('heading', { level: 2 })).toHaveTextContent('Attention 30');
    // The one group the filter leaves is what was asked for: it is open, all 30 rows of it
    // (up to `ASKED_OPEN_UP_TO`: the next test).
    expect(attention.getByRole('button', { name: 'Ready to merge 30' })).toHaveAttribute(
      'aria-expanded',
      'true',
    );
    expect(attentionRows()).toBe(30);
    expect(attention.getByRole('link', { name: 'Show everything' })).toHaveAttribute('href', '#/');
  });

  test('a group of what needs the reader, open under a small scope, is not left open when everything is shown', async () => {
    // Two pull requests ready to merge under the scope, 32 without it.
    const ready = bigOverview.attention.filter((item) => item.rule === 'pr-ready');
    const depot = ready.slice(0, 2).map((item, index) => ({
      ...item,
      ref: `initech/depot#${String(700 + index)}`,
    }));
    const overview = { ...bigOverview, attention: [...depot, ...ready] };
    await open(
      '#/?repo=initech/depot',
      fakeWorkstreamsApi({ overview: () => Promise.resolve(overview) }),
    );
    expect(screen.getByRole('button', { name: 'Ready to merge 2' })).toHaveAttribute(
      'aria-expanded',
      'true',
    );
    expect(attentionRows()).toBe(2);

    await act(async () => {
      window.location.hash = '#/';
      window.dispatchEvent(new HashChangeEvent('hashchange'));
      await Promise.resolve();
    });
    // Another list: its group starts by its own size, folded.
    expect(screen.getByRole('button', { name: 'Ready to merge 32' })).toHaveAttribute(
      'aria-expanded',
      'false',
    );
    expect(attentionRows()).toBe(0);
  });

  test.each([
    [ASKED_OPEN_UP_TO, 'true', ASKED_OPEN_UP_TO],
    [ASKED_OPEN_UP_TO + 1, 'false', 0],
    [900, 'false', 0],
  ])(
    'the one group a rule filter leaves, of %i rows, starts open: %s',
    async (length, open_, rows) => {
      const [ready] = bigOverview.attention.filter((item) => item.rule === 'pr-ready');
      if (ready === undefined) {
        throw new Error('the test data has no pull request ready to merge');
      }
      const many = Array.from({ length }, (_, index) => ({
        ...ready,
        ref: `acme/launchpad#${String(3000 + index)}`,
      }));
      const overview = {
        ...bigOverview,
        attention: [...bigOverview.attention.filter((item) => item.rule !== 'pr-ready'), ...many],
      };
      await open(
        '#/?rule=pr-ready',
        fakeWorkstreamsApi({ overview: () => Promise.resolve(overview) }),
      );
      // Past the bound it is one line behind its count, like any long group: the cards under
      // the list stay where a phone can reach them. One press shows the rows.
      const group = screen.getByRole('button', { name: `Ready to merge ${String(length)}` });
      expect(group).toHaveAttribute('aria-expanded', open_);
      expect(attentionRows()).toBe(rows);
      if (rows === 0) {
        fireEvent.click(group);
        expect(attentionRows()).toBe(length);
      }
    },
  );

  test('rule and repo combine: the scope is the filter by repo', async () => {
    await open('#/?repo=globex/orbit&rule=issue-orphan', api());
    const attention = region('Attention');
    expect(attention.getByRole('status')).toHaveTextContent(
      'Showing 300 of 1200 items, scoped to globex/orbit, under the rule In no workstream. 50 that need you are outside this scope. Show everything',
    );
    expect(attention.getByRole('combobox', { name: 'Rule' })).toHaveValue('issue-orphan');

    // Choosing another repo keeps the rule, and the choices stay open.
    fireEvent.click(attention.getByRole('button', { name: 'Scope to owners or repos' }));
    expect(window.location.hash).toBe('#/?repo=globex%2Forbit&rule=issue-orphan&show=scope');
    expect(attention.getByRole('link', { name: 'initech/depot 100' })).toHaveAttribute(
      'href',
      '#/?repo=globex%2Forbit&repo=initech%2Fdepot&rule=issue-orphan&show=scope',
    );
  });

  test('a rule that matches nothing says so, and says what is hidden', async () => {
    await open('#/?owner=initech&rule=pr-failing', api());
    const attention = region('Attention');
    expect(attention.getByRole('status')).toHaveTextContent('Showing 0 of 1200 items');
    expect(
      screen.getByRole('region', { name: 'Attention' }).querySelector('.empty'),
    ).toHaveTextContent('No item matches these filters: they hide all 1200 items.');
    expect(attention.getByRole('link', { name: 'Show everything' })).toBeInTheDocument();
  });

  test('a rule no item has is shown as the filter in force; what is no rule is ignored', async () => {
    const some = { ...bigOverview, attention: bigOverview.attention.slice(1) };
    const view = await open(
      '#/?rule=stale-source',
      fakeWorkstreamsApi({ overview: () => Promise.resolve(some) }),
    );
    expect(screen.getByRole('combobox', { name: 'Rule' })).toHaveValue('stale-source');
    expect(
      screen.getByRole('option', { name: 'stale-source (no item has it)' }),
    ).toBeInTheDocument();
    view.unmount();

    await open('#/?rule=everything&open=nothing', api());
    expect(screen.getByRole('combobox', { name: 'Rule' })).toHaveValue('');
    expect(region('Attention').getByRole('status')).toHaveTextContent('Showing all 1200 items');
  });

  test('the folds of the overview survive a reload', async () => {
    const first = await open('#/', api());
    fireEvent.click(screen.getByRole('button', { name: /Ready to start/ }));
    fireEvent.click(screen.getByRole('button', { name: 'Scope to owners or repos' }));
    expect(window.location.hash).toBe('#/?open=issue-ready&show=scope');
    first.unmount();
    await open(window.location.hash, api());
    expect(screen.getByRole('list', { name: 'Ready to start' }).children).toHaveLength(150);
    expect(screen.getByRole('list', { name: 'Owners' })).toBeInTheDocument();
  });
});

describe("the banner folds a source's errors", () => {
  function failingTo(count: number): Freshness {
    return {
      ...healthy,
      github: {
        ...current,
        complete: false,
        errors: Array.from({ length: count }, (_, index) => ({
          target: `acme/service-${String(index + 1).padStart(2, '0')}`,
          message: 'HTTP 502 from GitHub',
        })),
      },
    };
  }

  test('84 errors: the first five, and one control that says how many more', async () => {
    await open('#/pulls', pullsApi(manyPulls, failingTo(84)));
    const banner = region('Data freshness');
    const errors = () => within(banner.getByRole('list', { name: 'GitHub could not read' }));
    expect(errors().getAllByRole('listitem')).toHaveLength(ERRORS_FIRST);
    expect(errors().getAllByRole('listitem')[0]).toHaveTextContent(
      'acme/service-01: HTTP 502 from GitHub',
    );
    const [button, ...others] = banner.getAllByRole('button');
    expect(others).toEqual([]);
    expect(button).toHaveTextContent('Show 79 more in what GitHub could not read');
    expect(button).toHaveAttribute('aria-expanded', 'false');

    fireEvent.click(banner.getByRole('button'));
    expect(errors().getAllByRole('listitem')).toHaveLength(84);
    expect(window.location.hash).toBe('#/pulls?show=github-errors');
    expect(banner.getByRole('button')).toHaveTextContent('Show the first 5 only');

    // Still open under a filter: it is no group of the list.
    choose('State', 'merged');
    expect(window.location.hash).toBe('#/pulls?show=github-errors&state=merged');
    expect(errors().getAllByRole('listitem')).toHaveLength(84);

    fireEvent.click(banner.getByRole('button'));
    expect(errors().getAllByRole('listitem')).toHaveLength(ERRORS_FIRST);
    expect(window.location.hash).toBe('#/pulls?state=merged');
  });

  test("the sessions view's filters keep it open too", async () => {
    const sessions = { ...examples.sessions, freshness: failingTo(84) };
    await open(
      '#/sessions?show=github-errors',
      fakeWorkstreamsApi({ sessions: () => Promise.resolve(sessions) }),
    );
    choose('State', 'live');
    expect(window.location.hash).toBe('#/sessions?state=live&show=github-errors');
    expect(
      within(screen.getByRole('list', { name: 'GitHub could not read' })).getAllByRole('listitem'),
    ).toHaveLength(84);
    choose('Account', 'a2');
    expect(window.location.hash).toBe('#/sessions?state=live&account=a2&show=github-errors');
  });

  test('the fold is on every view, and opens from the address', async () => {
    const overview = { ...examples.overview, freshness: failingTo(84) };
    await open(
      '#/?show=github-errors',
      fakeWorkstreamsApi({ overview: () => Promise.resolve(overview) }),
    );
    expect(
      within(screen.getByRole('list', { name: 'GitHub could not read' })).getAllByRole('listitem'),
    ).toHaveLength(84);
  });

  test('five errors or fewer are all listed, with nothing to press', async () => {
    await open('#/pulls', pullsApi(manyPulls.slice(0, 2), failingTo(ERRORS_FIRST)));
    const banner = region('Data freshness');
    expect(
      within(banner.getByRole('list', { name: 'GitHub could not read' })).getAllByRole('listitem'),
    ).toHaveLength(ERRORS_FIRST);
    expect(banner.queryByRole('button')).toBeNull();
  });
});

describe('everything stays read-only, with every filter option', () => {
  const milestones: Milestone[] = [
    ...examples.milestones.milestones,
    {
      ...exampleItem(examples.milestones.milestones, 'acme/rocket/milestone/1'),
      number: 2,
      state: 'closed',
    },
  ];
  const freshness: Freshness = {
    ...healthy,
    github: {
      ...current,
      complete: false,
      errors: Array.from({ length: 8 }, (_, index) => ({
        target: `acme/service-${String(index)}`,
        message: 'HTTP 502 from GitHub',
      })),
    },
  };

  // Every state of every filter, at a size the check gets through: eight of each rule, and
  // fourteen pull requests with a long group, a merged one and two repos and authors.
  const seen = new Map<string, number>();
  const attention = bigOverview.attention.filter((item) => {
    seen.set(item.rule, (seen.get(item.rule) ?? 0) + 1);
    return (seen.get(item.rule) ?? 0) <= 8;
  });
  const somePulls = [
    ...manyPulls.slice(0, 7),
    ...manyPulls.slice(20, 22),
    ...manyPulls.slice(29, 34),
  ];

  test.each([
    // The view, how many buttons at least, and its filters (selects and search boxes).
    ['#/pulls', 3, 6],
    ['#/milestones', 1, 2],
    ['#/', 5, 1],
  ])(
    '%s: every fold pressed, every filter option chosen, every link clicked, and nothing sent',
    async (hash, buttons, filters) => {
      const watch = watchWrites(
        fakeWorkstreamsApi({
          pulls: () => Promise.resolve({ freshness, pulls: somePulls }),
          milestones: () => Promise.resolve({ freshness, milestones }),
          overview: () => Promise.resolve({ ...bigOverview, attention, freshness }),
        }),
      );
      await open(hash, watch.api);
      for (const button of screen.getAllByRole('button')) {
        expect(button).toHaveAttribute('type', 'button');
        expect(button).toHaveAttribute('aria-expanded');
      }
      // Every control is one a keyboard reaches by itself: a button, a select, a search box, a link.
      expect(document.querySelector('form, textarea, [contenteditable]')).toBeNull();
      expect(
        [...document.querySelectorAll('input')].map((input) => input.getAttribute('type')),
      ).toEqual(hash === '#/pulls' ? ['search'] : []);
      const pressed = await watch.pressEverything();
      expect(pressed.filters).toBe(filters);
      expect(pressed.buttons).toBeGreaterThanOrEqual(buttons);
      expect(pressed.links).toBeGreaterThan(5);
      watch.expectOnlyReads();
      expect(window.location.hash).toBe(hash);
    },
    120_000,
  );
});
