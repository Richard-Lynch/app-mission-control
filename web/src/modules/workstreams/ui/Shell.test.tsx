import { act, render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, test } from 'vitest';

import { fakeWorkstreamsApi } from '../test/fakeWorkstreamsApi.ts';
import { Shell } from './Shell.tsx';

/** Open the app at `hash`, as a reload or a bookmark of that URL does. */
async function open(hash: string) {
  window.location.hash = hash;
  const view = render(<Shell api={fakeWorkstreamsApi()} />);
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

  test('focus order: the name, the four views, then the content', async () => {
    const user = userEvent.setup();
    await open('#/milestones');
    await screen.findByRole('region', { name: 'Data freshness' });
    const order: (string | null)[] = [];
    for (let stop = 0; stop < 6; stop += 1) {
      await user.tab();
      order.push(document.activeElement?.textContent ?? null);
    }
    expect(order).toEqual([
      'Mission control',
      'Overview',
      'Sessions',
      'Milestones',
      'Pull requests',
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

  test.each(['#/', '#/workstreams/acme/rocket/1', '#/sessions', '#/milestones', '#/pulls'])(
    '%s has no control that changes anything: links and filters only',
    async (hash) => {
      await open(hash);
      await screen.findByRole('region', { name: 'Data freshness' });
      // The only buttons show or hide part of a list (the attention list's folds).
      for (const button of screen.queryAllByRole('button')) {
        expect(button).toHaveAttribute('type', 'button');
        expect(button).toHaveAttribute('aria-expanded');
      }
      expect(document.querySelector('form, input, textarea, [contenteditable]')).toBeNull();
      // Every link out goes to GitHub, and nowhere else.
      const out = [...document.querySelectorAll<HTMLAnchorElement>('a[href^="http"]')];
      expect(out.every((link) => link.href.startsWith('https://github.com/'))).toBe(true);
    },
  );
});
