import { act, fireEvent, render, screen, within } from '@testing-library/react';
import { afterEach, describe, expect, test } from 'vitest';

import type { Scope } from '../domain/rules.ts';
import type { AttentionItem, SourceFreshness } from '../domain/schemas.ts';
import { bigAct, bigOverview, bigWatch } from '../test/bigOverview.ts';
import { examples, fakeWorkstreamsApi, nth } from '../test/fakeWorkstreamsApi.ts';
import { Attention, OPEN_UP_TO } from './Attention.tsx';
import { Shell } from './Shell.tsx';

const current: SourceFreshness = {
  collected_at: '2026-01-01T12:00:00Z',
  age_s: 60,
  stale: false,
  stale_after_s: 900,
  complete: true,
  errors: [],
};
const healthy = { github: current, sessions: current, system: null };
const big = bigOverview.attention;

function show(items: readonly AttentionItem[], scope?: Scope) {
  const view = render(<Attention items={items} freshness={healthy} scope={scope} />);
  return { ...view, attention: within(screen.getByRole('region', { name: 'Attention' })) };
}

function rows(): Element[] {
  return [...document.querySelectorAll('.attention .row')];
}

/** The rows of what needs the reader that are on the page. */
function acts(): Element[] {
  return [...document.querySelectorAll('.attention--act .row')];
}

/** A fold by its words. Not by role: with a thousand rows open, a query by role is too slow. */
function fold(name: string): HTMLElement {
  const found = [...document.querySelectorAll<HTMLElement>('button.fold')].find(
    (button) => button.textContent === name,
  );
  if (found === undefined) {
    throw new Error(`no fold reads ${name}`);
  }
  return found;
}

/** The rows of the open group named `label`; null when it is folded. */
function opened(label: string): Element[] | null {
  const list = document.querySelector(`.group > ul[aria-label="${label}"]`);
  return list === null ? null : [...list.children];
}

afterEach(() => {
  window.location.hash = '';
});

describe('a backlog of 1,200 items, 1,100 of them only worth a look', () => {
  test('the snapshot is that size', () => {
    expect(big).toHaveLength(1200);
    expect(bigAct).toHaveLength(100);
    expect(bigWatch).toHaveLength(1100);
    expect(bigOverview.counts).toMatchObject({ attention_act: 100, attention_watch: 1100 });
  });

  test('what needs the reader is one line per rule, and so is the rest: only a short group is open', () => {
    const { attention } = show(big);
    expect(attention.getByRole('heading', { level: 2 })).toHaveTextContent('Attention 1200');
    expect(attention.getAllByRole('heading', { level: 3 }).map((h) => h.textContent)).toEqual([
      'Needs you 100',
      'Worth a look 1100',
    ]);
    const needs = within(attention.getByRole('list', { name: 'Needs you' }));
    expect(needs.getAllByRole('heading', { level: 4 }).map((h) => h.textContent)).toEqual([
      'No fresh data 1',
      'Checks failing 40',
      'Ready to merge 30',
      'Waiting on you 29',
    ]);
    // The one item of the short group: a long one is its line and its count (W11).
    expect(acts()).toHaveLength(1);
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

    const groups = within(attention.getByRole('list', { name: 'Worth a look' }));
    expect(
      groups
        .getAllByRole('button')
        .map((button) => [button.textContent, button.getAttribute('aria-expanded')]),
    ).toEqual([
      ['Partial data 1', 'true'],
      ['Session failed 49', 'false'],
      ['Ready to start 150', 'false'],
      ['In no workstream 900', 'false'],
    ]);
    // One row of each of the two groups short enough to start open: the other 1,198 are not on
    // the page until their group is opened.
    expect(rows()).toHaveLength(2);
  });

  test('nothing that is only worth a look comes before something that needs the reader', () => {
    show(big);
    // With every group of what needs the reader shown in full.
    for (const group of document.querySelectorAll(
      '.attention--act button.fold[aria-expanded="false"]',
    )) {
      fireEvent.click(group);
    }
    const needs = [...document.querySelectorAll('.row--act')];
    const first = nth([...document.querySelectorAll('.attention--watch')], 0);
    expect(needs).toHaveLength(100);
    for (const row of needs) {
      expect(row.compareDocumentPosition(first) & Node.DOCUMENT_POSITION_FOLLOWING).not.toBe(0);
    }
    // Between the last of them and the end of the list there are four lines, not 1,100 rows.
    expect(document.querySelectorAll('.attention--watch .group')).toHaveLength(4);
    expect(document.querySelectorAll('.attention--watch .row')).toHaveLength(1);
  });

  test('a group opens on demand and closes again', () => {
    show(big);
    expect(opened('In no workstream')).toBeNull();

    fireEvent.click(fold('In no workstream 900'));
    expect(fold('In no workstream 900')).toHaveAttribute('aria-expanded', 'true');
    expect(opened('In no workstream')).toHaveLength(900);
    const list = document.querySelector('.group > ul[aria-label="In no workstream"]');
    expect(fold('In no workstream 900')).toHaveAttribute('aria-controls', list?.id);
    expect(
      list?.querySelector('a[href="https://github.com/initech/depot/issues/3007"]'),
    ).toHaveTextContent('issue-orphan initech/depot 7');

    fireEvent.click(fold('In no workstream 900'));
    expect(fold('In no workstream 900')).toHaveAttribute('aria-expanded', 'false');
    expect(fold('In no workstream 900')).not.toHaveAttribute('aria-controls');
    expect(opened('In no workstream')).toBeNull();
  });

  test('a short group starts open and can be closed', () => {
    const { attention } = show(big);
    expect(attention.getByRole('list', { name: 'Partial data' })).toHaveTextContent(
      'sessions collector',
    );
    fireEvent.click(fold('Partial data 1'));
    expect(attention.queryByRole('list', { name: 'Partial data' })).toBeNull();
  });

  test('what the reader opened or closed holds when the next answer counts differently', () => {
    const orphans = bigWatch.filter((item) => item.rule === 'issue-orphan');
    const { rerender } = show(orphans);
    fireEvent.click(fold('In no workstream 900'));
    rerender(<Attention items={orphans.slice(0, 700)} freshness={healthy} />);
    expect(opened('In no workstream')).toHaveLength(700);

    fireEvent.click(fold('In no workstream 700'));
    rerender(<Attention items={orphans.slice(0, 2)} freshness={healthy} />);
    expect(fold('In no workstream 2')).toHaveAttribute('aria-expanded', 'false');
    expect(opened('In no workstream')).toBeNull();
  });

  test('a group the reader has not pressed does not fold itself when a poll takes it past the open size', () => {
    const orphans = bigWatch.filter((item) => item.rule === 'issue-orphan');
    // First poll: short enough to start open, and the reader is reading it.
    const { rerender } = show(orphans.slice(0, OPEN_UP_TO));
    expect(fold(`In no workstream ${String(OPEN_UP_TO)}`)).toHaveAttribute('aria-expanded', 'true');
    expect(opened('In no workstream')).toHaveLength(OPEN_UP_TO);

    // Second poll: one more. Nothing was pressed, and the rows stay where they were.
    rerender(<Attention items={orphans.slice(0, OPEN_UP_TO + 1)} freshness={healthy} />);
    expect(fold(`In no workstream ${String(OPEN_UP_TO + 1)}`)).toHaveAttribute(
      'aria-expanded',
      'true',
    );
    expect(opened('In no workstream')).toHaveLength(OPEN_UP_TO + 1);

    // And however long it gets after that.
    rerender(<Attention items={orphans} freshness={healthy} />);
    expect(opened('In no workstream')).toHaveLength(900);
  });

  test('nor does a folded group open itself when a poll makes it short', () => {
    const orphans = bigWatch.filter((item) => item.rule === 'issue-orphan');
    const { rerender } = show(orphans);
    rerender(<Attention items={orphans.slice(0, 2)} freshness={healthy} />);
    expect(fold('In no workstream 2')).toHaveAttribute('aria-expanded', 'false');
    expect(opened('In no workstream')).toBeNull();
  });

  test('a group that went away and came back starts by its size again', () => {
    const orphans = bigWatch.filter((item) => item.rule === 'issue-orphan');
    const { rerender } = show(orphans);
    rerender(<Attention items={[]} freshness={healthy} />);
    rerender(<Attention items={orphans.slice(0, 2)} freshness={healthy} />);
    expect(opened('In no workstream')).toHaveLength(2);
  });

  test(`a group starts open with up to ${String(OPEN_UP_TO)} items, and folded with more`, () => {
    const orphans = bigWatch.filter((item) => item.rule === 'issue-orphan');
    const first = show(orphans.slice(0, OPEN_UP_TO));
    expect(rows()).toHaveLength(OPEN_UP_TO);
    first.unmount();
    show(orphans.slice(0, OPEN_UP_TO + 1));
    expect(rows()).toHaveLength(0);
  });
});

describe('scoped to chosen owners or repos', () => {
  test('with no scope everything is shown, and the scope says so', () => {
    const { attention } = show(big, { owners: [], repos: [] });
    expect(attention.getByRole('status')).toHaveTextContent(
      'Showing all 1200 items, from every owner and repo.',
    );
    expect(attention.queryByRole('link', { name: 'Show everything' })).toBeNull();
    expect(attention.getByRole('heading', { level: 2 })).toHaveTextContent('Attention 1200');
  });

  test('an owner: its items, and those that name no repo, which no scope hides', () => {
    const { attention } = show(big, { owners: ['globex'], repos: [] });
    // 30 PRs and 300 issues of globex, and 70 sessions and sources that name no repo.
    expect(attention.getByRole('status')).toHaveTextContent(
      'Showing 400 of 1200 items, scoped to globex. 50 that need you are outside this scope. 70 items name no repo, so no scope hides them. Show everything',
    );
    expect(attention.getByRole('link', { name: 'Show everything' })).toHaveAttribute('href', '#/');
    expect(attention.getByRole('heading', { level: 2 })).toHaveTextContent('Attention 400');
    expect(attention.getAllByRole('heading', { level: 3 }).map((h) => h.textContent)).toEqual([
      'Needs you 50',
      'Worth a look 350',
    ]);
    fireEvent.click(attention.getByRole('button', { name: /Ready to merge/ }));
    fireEvent.click(attention.getByRole('button', { name: /Waiting on you/ }));
    const needs = acts();
    expect(needs).toHaveLength(50);
    expect(needs.filter((row) => row.textContent.includes('globex/orbit'))).toHaveLength(30);
    expect(needs.filter((row) => row.textContent.includes('acme/'))).toHaveLength(0);
    expect(fold('In no workstream 300')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /Ready to start/ })).toBeNull();
  });

  test('what needs the reader outside the scope is counted, never only left out', () => {
    // initech has nothing that needs the reader: all 80 placed items that do are outside it.
    const { attention } = show(big, { owners: ['initech'], repos: [] });
    const said = attention.getByText('80 that need you are outside this scope.');
    expect(said.tagName).toBe('STRONG');
    // Not by colour alone: the shape of what needs the reader is beside the words.
    expect(said.querySelector('.mark')).not.toBeNull();
    expect(attention.getByRole('status')).toContainElement(said);
    // The 20 that name no repo are shown, so they are not counted as outside.
    expect(attention.getByRole('heading', { level: 3, name: /Needs you/ })).toHaveTextContent(
      'Needs you 20',
    );
  });

  test('one outside is said in the singular, and none is not said', () => {
    const one = [nth(bigAct, 1), ...bigWatch.filter((item) => item.rule === 'issue-orphan')];
    const first = show(one, { owners: ['globex'], repos: [] });
    expect(first.attention.getByRole('status')).toHaveTextContent(
      'Showing 300 of 901 items, scoped to globex. 1 that needs you is outside this scope. Show everything',
    );
    first.unmount();
    // Only what is worth a look is outside: the count is of what needs the reader.
    const { attention } = show(one, { owners: ['acme'], repos: [] });
    expect(attention.getByRole('status')).toHaveTextContent(
      'Showing 501 of 901 items, scoped to acme. Show everything',
    );
    expect(attention.getByRole('status')).not.toHaveTextContent('outside this scope');
  });

  test('with no scope nothing is outside it', () => {
    const { attention } = show(big, { owners: [], repos: [] });
    expect(attention.getByRole('status')).not.toHaveTextContent('outside this scope');
  });

  test('a repo and an owner together show what is in either', () => {
    const { attention } = show(big, { owners: ['initech'], repos: ['acme/rocket'] });
    // acme/rocket: 40 PRs, 150 issues and the 10 sessions of its workstream. initech: 100 issues.
    expect(attention.getByRole('status')).toHaveTextContent(
      'Showing 370 of 1200 items, scoped to initech, acme/rocket.',
    );
    expect(fold('Ready to start 150')).toBeInTheDocument();
    expect(fold('In no workstream 100')).toBeInTheDocument();
  });

  test('the owners and repos to choose from are listed on demand, each with its count', () => {
    const scope = { owners: ['globex'], repos: ['acme/rocket'] };
    const { attention } = show(big, scope);
    expect(attention.queryByRole('list', { name: 'Owners' })).toBeNull();

    fireEvent.click(fold('Scope to owners or repos'));
    const owners = within(attention.getByRole('list', { name: 'Owners' })).getAllByRole('link');
    expect(owners.map((link) => [link.textContent, link.getAttribute('href')])).toEqual([
      // Each keeps the choices open (`show=scope`): the fold is in the address too (W13).
      ['acme 700', '#/?owner=acme&owner=globex&repo=acme%2Frocket&show=scope'],
      // Chosen: following it takes it off.
      ['globex 330', '#/?repo=acme%2Frocket&show=scope'],
      ['initech 100', '#/?owner=globex&owner=initech&repo=acme%2Frocket&show=scope'],
    ]);
    expect(owners.map((link) => link.getAttribute('aria-current'))).toEqual([null, 'true', null]);
    expect(nth(owners, 1).querySelector('.mark')).not.toBeNull();
    expect(nth(owners, 0).querySelector('.mark')).toBeNull();

    const repos = within(attention.getByRole('list', { name: 'Repos' })).getAllByRole('link');
    expect(repos.map((link) => [link.textContent, link.getAttribute('href')])).toEqual([
      ['acme/launchpad 500', '#/?owner=globex&repo=acme%2Flaunchpad&repo=acme%2Frocket&show=scope'],
      ['acme/rocket 200', '#/?owner=globex&show=scope'],
      ['globex/orbit 330', '#/?owner=globex&repo=acme%2Frocket&repo=globex%2Forbit&show=scope'],
      ['initech/depot 100', '#/?owner=globex&repo=acme%2Frocket&repo=initech%2Fdepot&show=scope'],
    ]);

    fireEvent.click(fold('Scope to owners or repos'));
    expect(attention.queryByRole('list', { name: 'Owners' })).toBeNull();
  });

  test('a scope nothing is in says so, can be seen and can be taken off', () => {
    const placed = big.filter((item) => item.url !== null);
    const { attention } = show(placed, { owners: [], repos: ['hooli/nowhere'] });
    expect(attention.getByRole('status')).toHaveTextContent(
      'Showing 0 of 1120 items, scoped to hooli/nowhere. 70 that need you are outside this scope. Show everything',
    );
    expect(attention.getByText('Nothing in this scope needs you right now.')).toBeInTheDocument();
    expect(attention.queryByRole('heading', { level: 3 })).toBeNull();

    fireEvent.click(fold('Scope to owners or repos'));
    const chosen = attention.getByRole('link', { name: 'hooli/nowhere 0' });
    expect(chosen).toHaveAttribute('aria-current', 'true');
    expect(chosen).toHaveAttribute('href', '#/?show=scope');
  });

  test('one item that names no repo is said in the singular', () => {
    const items = [nth(bigAct, 0), ...bigAct.filter((item) => item.rule === 'pr-ready')];
    const { attention } = show(items, { owners: ['acme'], repos: [] });
    expect(attention.getByRole('status')).toHaveTextContent(
      'Showing 1 of 31 items, scoped to acme. 30 that need you are outside this scope. 1 item names no repo, so no scope hides it.',
    );
  });

  test('an empty scoped list does not claim more than its sources know', () => {
    const stale = { ...current, stale: true };
    render(
      <Attention
        items={bigAct.filter((item) => item.rule === 'pr-ready')}
        freshness={{ github: stale, sessions: current, system: null }}
        scope={{ owners: ['acme'], repos: [] }}
      />,
    );
    expect(
      screen.getByText(
        'Nothing in this scope needs you right now. But GitHub data is stale, so this may not be all.',
      ),
    ).toBeInTheDocument();
  });

  test('when no item names a repo and all are under one rule there is nothing to narrow to, and no control', () => {
    const { attention } = show(
      big.filter((item) => item.ref === 'source:github'),
      { owners: [], repos: [] },
    );
    expect(attention.queryByRole('status')).toBeNull();
    expect(attention.queryByRole('combobox')).toBeNull();
    expect(attention.queryByRole('button', { name: 'Scope to owners or repos' })).toBeNull();
  });

  test('a scope from the URL is still said, and can be taken off, when no item names a repo', () => {
    const sources = big.filter((item) => item.ref.startsWith('source:'));
    const { attention } = show(sources, { owners: ['acme'], repos: [] });
    expect(attention.getByRole('status')).toHaveTextContent(
      'Showing 2 of 2 items, scoped to acme. 2 items name no repo, so no scope hides them. Show everything',
    );
    fireEvent.click(fold('Scope to owners or repos'));
    expect(attention.getByRole('link', { name: 'acme 0' })).toHaveAttribute(
      'href',
      '#/?show=scope',
    );
    expect(attention.queryByRole('list', { name: 'Repos' })).toBeNull();
  });

  test("a list that is not given a scope (a workstream's own) has no scope control", () => {
    const { attention } = show(big);
    expect(attention.queryByRole('status')).toBeNull();
    expect(attention.queryByRole('button', { name: 'Scope to owners or repos' })).toBeNull();
  });
});

describe('the scope lives in the URL', () => {
  async function open(hash: string) {
    window.location.hash = hash;
    const view = render(
      <Shell api={fakeWorkstreamsApi({ overview: () => Promise.resolve(bigOverview) })} />,
    );
    await screen.findByRole('region', { name: 'Attention' });
    return view;
  }

  /** Follow a link of the app: the hash changes under it. */
  async function follow(link: HTMLElement) {
    await act(async () => {
      window.location.hash = link.getAttribute('href') ?? '';
      window.dispatchEvent(new HashChangeEvent('hashchange'));
      await Promise.resolve();
    });
  }

  test('a scoped overview opens from its URL alone, and again after a reload', async () => {
    const first = await open('#/?owner=initech');
    expect(screen.getByRole('status')).toHaveTextContent(
      'Showing 170 of 1200 items, scoped to initech.',
    );
    expect(document.title).toBe('Overview | Mission control');
    first.unmount();
    await open(window.location.hash);
    expect(screen.getByRole('status')).toHaveTextContent(
      'Showing 170 of 1200 items, scoped to initech.',
    );
    // Only the attention list is scoped: the workstreams are all still there.
    expect(screen.getByRole('link', { name: 'Epic: first flight' })).toBeInTheDocument();
  });

  test('choosing is following a link: the URL changes and the list with it, without a reload', async () => {
    await open('#/');
    expect(screen.getByRole('status')).toHaveTextContent('Showing all 1200 items');
    fireEvent.click(fold('Scope to owners or repos'));

    await follow(screen.getByRole('link', { name: 'initech 100' }));
    expect(window.location.hash).toBe('#/?owner=initech&show=scope');
    expect(screen.getByRole('status')).toHaveTextContent('Showing 170 of 1200 items');
    // The same view, not a new page: the choices are still open, and the overview is still current.
    expect(screen.getByRole('link', { name: 'initech 100' })).toHaveAttribute(
      'aria-current',
      'true',
    );
    expect(screen.getByRole('link', { name: 'Overview' })).toHaveAttribute('aria-current', 'page');

    await follow(screen.getByRole('link', { name: 'acme/rocket 200' }));
    expect(window.location.hash).toBe('#/?owner=initech&repo=acme%2Frocket&show=scope');
    expect(screen.getByRole('status')).toHaveTextContent('Showing 370 of 1200 items');

    await follow(screen.getByRole('link', { name: 'Show everything' }));
    expect(window.location.hash).toBe('#/');
    expect(screen.getByRole('status')).toHaveTextContent('Showing all 1200 items');
  });

  test('a scoped overview says how many that need the reader are in repos outside the scope', async () => {
    await open('#/?repo=initech/depot');
    const attention = within(screen.getByRole('region', { name: 'Attention' }));
    expect(attention.getByRole('status')).toHaveTextContent(
      'Showing 170 of 1200 items, scoped to initech/depot. 80 that need you are outside this scope. 70 items name no repo, so no scope hides them. Show everything',
    );
    // None of the 40 failing PRs of acme/rocket is on the page; the count is what says they exist.
    expect(rows().filter((row) => row.textContent.includes('Checks failing'))).toHaveLength(0);
    expect(bigOverview.counts.attention_act).toBe(100);

    await follow(attention.getByRole('link', { name: 'Show everything' }));
    expect(screen.getByRole('status')).not.toHaveTextContent('outside this scope');
    // Now they are: behind the line that counts them, and all there when it is pressed.
    expect(fold('Checks failing 40')).toHaveAttribute('aria-expanded', 'false');
    fireEvent.click(fold('Checks failing 40'));
    expect(rows().filter((row) => row.textContent.includes('Checks failing'))).toHaveLength(40);
  });

  test('a group left open under a small scope is not left open, unpressed, when everything is shown', async () => {
    // Two open issues in no workstream under the scope, 802 without it.
    const orphans = bigWatch.filter((item) => item.rule === 'issue-orphan');
    const depot = orphans.filter((item) => item.ref.startsWith('initech/depot#')).slice(0, 2);
    const others = orphans.filter((item) => !item.ref.startsWith('initech/depot#'));
    const overview = { ...bigOverview, attention: [...depot, ...others] };
    window.location.hash = '#/?repo=initech/depot';
    render(<Shell api={fakeWorkstreamsApi({ overview: () => Promise.resolve(overview) })} />);
    await screen.findByRole('region', { name: 'Attention' });
    // Short enough to start open; the reader presses nothing.
    expect(fold('In no workstream 2')).toHaveAttribute('aria-expanded', 'true');
    expect(opened('In no workstream')).toHaveLength(2);

    await follow(screen.getByRole('link', { name: 'Show everything' }));
    // Another list: its group starts by its own size, folded, with none of its 802 rows on the page.
    expect(fold('In no workstream 802')).toHaveAttribute('aria-expanded', 'false');
    expect(opened('In no workstream')).toBeNull();
    expect(rows()).toHaveLength(0);

    // And back under the scope it starts open again, whatever was pressed in between.
    fireEvent.click(fold('In no workstream 802'));
    expect(opened('In no workstream')).toHaveLength(802);
    fireEvent.click(fold('Scope to owners or repos'));
    await follow(screen.getByRole('link', { name: 'initech/depot 2' }));
    expect(opened('In no workstream')).toHaveLength(2);
  });

  test('the example overview scoped to a repo', async () => {
    window.location.hash = '#/?repo=acme/launchpad';
    render(<Shell api={fakeWorkstreamsApi()} />);
    const attention = within(await screen.findByRole('region', { name: 'Attention' }));
    expect(examples.overview.attention).toHaveLength(7);
    // Three items of the repo, and the sessions source, which names none. The PR and the session
    // of acme/rocket that need the reader are not shown, and are counted.
    expect(attention.getByRole('status')).toHaveTextContent(
      'Showing 4 of 7 items, scoped to acme/launchpad. 2 that need you are outside this scope. 1 item names no repo, so no scope hides it.',
    );
    expect(rows().map((row) => row.textContent)).toEqual([
      'Gantry paint spec acme/launchpad#9Checks failing',
      'sessions collectorPartial data',
      'Fuel line checks acme/launchpad#8Ready to start in acme/rocket#1',
      'Repaint the gantry acme/launchpad#7In no workstream',
    ]);
  });
});
