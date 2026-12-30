import { act, render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, test, vi } from 'vitest';

import type { WorkstreamsApi } from '../ports/WorkstreamsApi.ts';
import { fakeWorkstreamsApi } from '../test/fakeWorkstreamsApi.ts';
import { watchWrites } from '../test/readOnly.ts';
import { Shell } from './Shell.tsx';

/** The label of the pull requests view's search box. */
const SEARCH = 'Title or ref holds';

/** Open the app at `hash`, as a reload or a bookmark of that URL does. */
async function open(hash: string, api: WorkstreamsApi = fakeWorkstreamsApi()) {
  window.location.hash = hash;
  const view = render(<Shell api={api} />);
  await screen.findByRole('heading', { level: 1 });
  return view;
}

/** Follow a link or the back button: the hash changes under the running app. */
async function go(hash: string) {
  await act(async () => {
    window.location.hash = hash;
    window.dispatchEvent(new HashChangeEvent('hashchange'));
    await Promise.resolve();
  });
}

afterEach(() => {
  window.location.hash = '';
  document.title = '';
});

describe('each view has its own URL and survives a reload', () => {
  test.each([
    ['', 'Overview', 'Overview | Mission control'],
    ['#/', 'Overview', 'Overview | Mission control'],
    ['#/sessions', 'Sessions and teams', 'Sessions and teams | Mission control'],
    ['#/milestones', 'Milestones', 'Milestones | Mission control'],
    ['#/pulls', 'Pull requests', 'Pull requests | Mission control'],
    ['#/system', 'System', 'System | Mission control'],
  ])('%j opens %s', async (hash, heading, title) => {
    const first = await open(hash);
    expect(screen.getByRole('heading', { level: 1 })).toHaveTextContent(heading);
    expect(document.title).toBe(title);
    await screen.findByRole('region', { name: 'Data freshness' });

    // A reload: the app starts again from nothing but the URL.
    first.unmount();
    await open(window.location.hash);
    expect(screen.getByRole('heading', { level: 1 })).toHaveTextContent(heading);
  });

  test('a workstream opens from its URL alone', async () => {
    const first = await open('#/workstreams/acme/rocket/1');
    expect(
      await screen.findByRole('heading', { level: 1, name: 'Epic: first flight' }),
    ).toBeVisible();
    expect(document.title).toBe('Workstream | Mission control');
    first.unmount();
    await open('#/workstreams/acme/rocket/1');
    expect(await screen.findByRole('region', { name: 'Issues' })).toBeInTheDocument();
  });

  test('the session filters are part of the URL', async () => {
    await open('#/sessions?state=failed&account=a2');
    await screen.findByRole('region', { name: 'Data freshness' });
    expect(screen.getByRole('combobox', { name: 'State' })).toHaveValue('failed');
    expect(screen.getByRole('combobox', { name: 'Account' })).toHaveValue('a2');
    expect(screen.getByRole('status')).toHaveTextContent('Showing 1 of 4 sessions');
  });

  test('an address that names no view says so and points home', async () => {
    await open('#/nowhere');
    expect(screen.getByRole('heading', { level: 1 })).toHaveTextContent('Nothing here');
    expect(screen.getByRole('link', { name: 'Go to the overview' })).toHaveAttribute('href', '#/');
    expect(document.title).toBe('Nothing here | Mission control');
  });
});

describe('the frame', () => {
  test('landmarks: a banner with the navigation, and one main', async () => {
    await open('#/');
    const header = within(screen.getByRole('banner'));
    expect(header.getByRole('link', { name: 'Mission control' })).toHaveAttribute('href', '#/');
    const nav = within(header.getByRole('navigation', { name: 'Views' }));
    expect(
      nav.getAllByRole('link').map((link) => [link.textContent, link.getAttribute('href')]),
    ).toEqual([
      ['Overview', '#/'],
      ['Sessions', '#/sessions'],
      ['Milestones', '#/milestones'],
      ['Pull requests', '#/pulls'],
      ['System', '#/system'],
    ]);
    expect(screen.getAllByRole('main')).toHaveLength(1);
    expect(screen.getAllByRole('heading', { level: 1 })).toHaveLength(1);
  });

  test('the navigation marks the current view, and none on a workstream', async () => {
    await open('#/pulls');
    const nav = within(screen.getByRole('navigation', { name: 'Views' }));
    const current = () =>
      nav
        .getAllByRole('link')
        .filter((link) => link.getAttribute('aria-current') === 'page')
        .map((link) => link.textContent);
    expect(current()).toEqual(['Pull requests']);
    await go('#/sessions?state=live');
    expect(current()).toEqual(['Sessions']);
    await go('#/workstreams/acme/rocket/1');
    expect(current()).toEqual([]);
  });

  test('focus order: the name, the five views, then the content', async () => {
    const user = userEvent.setup();
    await open('#/milestones');
    await screen.findByRole('region', { name: 'Data freshness' });
    const order: (string | null)[] = [];
    for (let stop = 0; stop < 9; stop += 1) {
      await user.tab();
      const at = document.activeElement;
      order.push(
        at instanceof HTMLSelectElement
          ? `filter: ${at.closest('label')?.firstChild?.textContent ?? ''}`
          : (at?.textContent ?? null),
      );
    }
    // The filters are reached by the keyboard, in reading order, before the rows they narrow.
    expect(order).toEqual([
      'Mission control',
      'Overview',
      'Sessions',
      'Milestones',
      'Pull requests',
      'System',
      'filter: Repo',
      'filter: State',
      'Pad refit',
    ]);
  });

  test('following a link shows the new view and moves focus to it', async () => {
    await open('#/');
    expect(document.body).toHaveFocus();
    await screen.findByRole('link', { name: 'Epic: first flight' });

    await go('#/workstreams/acme/rocket/1');
    expect(
      await screen.findByRole('heading', { level: 1, name: 'Epic: first flight' }),
    ).toBeVisible();
    expect(screen.getByRole('main')).toHaveFocus();
    expect(document.title).toBe('Workstream | Mission control');

    await go('#/');
    expect(screen.getByRole('heading', { level: 1 })).toHaveTextContent('Overview');
  });

  test('changing a filter does not take focus away from it', async () => {
    const user = userEvent.setup();
    await open('#/sessions');
    await screen.findByRole('region', { name: 'Data freshness' });
    const state = screen.getByRole('combobox', { name: 'State' });
    await user.selectOptions(state, 'Busy');
    await act(async () => {
      window.dispatchEvent(new HashChangeEvent('hashchange'));
      await Promise.resolve();
    });
    expect(window.location.hash).toBe('#/sessions?state=busy');
    expect(screen.getByRole('combobox', { name: 'State' })).toHaveValue('busy');
    expect(screen.getByRole('main')).not.toHaveFocus();
    expect(screen.getByRole('status')).toHaveTextContent('Showing 1 of 4 sessions');
  });

  test.each([
    // The address, the buttons the check presses there, its filters, and a link it follows.
    // The buttons are counted as the page makes them: a group under another rule is another
    // list with a button of its own (W11), so the overview's seven on the page as it opens
    // (the scope picker, six groups) come to fifteen with those each rule alone brings. The
    // example data has no group long enough to fold on the last four views.
    ['#/', 15, ['Rule'], 'Overview'],
    // A scope is chosen by following a link, which the check never does: it is opened here.
    ['#/?repo=initech/depot', 3, ['Rule'], 'Show everything'],
    ['#/workstreams/acme/rocket/1', 4, [], 'Overview'],
    // The links that only filters matching nothing bring onto the page.
    ['#/sessions', 0, ['State', 'Account'], 'Show every session'],
    ['#/milestones', 0, ['Repo', 'State'], 'Show every milestone'],
    ['#/system', 0, [], 'acme/rocket#1'],
    [
      '#/pulls',
      0,
      ['Repo', 'State', 'Author', 'Checks', 'Review', SEARCH],
      'Show every pull request',
    ],
  ])(
    '%s has no control that changes anything: links and filters only',
    async (hash, buttons, filters, reached) => {
      const watch = watchWrites(fakeWorkstreamsApi());
      const clicked = new Set<string | null>();
      const noted = (event: Event) => {
        if (event.target instanceof HTMLAnchorElement) {
          clicked.add(event.target.textContent);
        }
      };
      document.addEventListener('click', noted);
      await open(hash, watch.api);
      await screen.findByRole('region', { name: 'Data freshness' });
      // The only buttons show or hide part of a list (the folds, W11).
      for (const button of screen.queryAllByRole('button')) {
        expect(button).toHaveAttribute('type', 'button');
        expect(button).toHaveAttribute('aria-expanded');
      }
      // The only form controls are the lists' filters (W12): a select each and, on the pull
      // requests view, a search box in no form. They write the URL and nothing else.
      expect(
        [...document.querySelectorAll('form, input, select, textarea, [contenteditable]')].map(
          (control) => [control.tagName, control.closest('label')?.firstChild?.textContent],
        ),
      ).toEqual(filters.map((name) => [name === SEARCH ? 'INPUT' : 'SELECT', name]));
      // Every button pressed twice, the filters' options chosen (every combination of two
      // filters, readOnly.ts) and the search box typed in, and after each of those interactions
      // every link then on the page clicked, in-app or out: nothing was sent, and nothing was
      // asked of the API but its reads.
      const pressed = await watch.pressEverything();
      document.removeEventListener('click', noted);
      expect(clicked).toContain(reached);
      expect(pressed.filters).toBe(filters.length);
      // Exactly: every button the view ever puts on the page under its filters, those that
      // only a filter or another press brings there among them. A new one shows here.
      expect(pressed.buttons).toBe(buttons);
      // The navigation at least, and whatever the view links to inside the app.
      expect(pressed.links).toBeGreaterThanOrEqual(6);
      watch.expectOnlyReads();
      // Every link out goes to GitHub, and nowhere else.
      const out = [...document.querySelectorAll<HTMLAnchorElement>('a[href^="http"]')];
      expect(out.every((link) => link.href.startsWith('https://github.com/'))).toBe(true);
    },
  );

  test('the page for an address that names no view sends nothing either', async () => {
    const watch = watchWrites(fakeWorkstreamsApi());
    await open('#/nowhere', watch.api);
    const home = screen.getByRole('link', { name: 'Go to the overview' });
    const clicked = vi.fn();
    home.addEventListener('click', clicked);
    expect(document.querySelector('button, form, input, select, textarea')).toBeNull();
    // The name, the five views and the way home.
    expect(await watch.pressEverything()).toEqual({ buttons: 0, filters: 0, links: 7 });
    expect(clicked).toHaveBeenCalledTimes(1);
    watch.expectOnlyReads();
  });
});
