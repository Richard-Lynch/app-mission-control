import { render, screen, within } from '@testing-library/react';
import { describe, expect, test } from 'vitest';

import { HttpError } from '../../../common/errors.ts';
import type { Workstream } from '../domain/schemas.ts';
import type { WorkstreamsApi } from '../ports/WorkstreamsApi.ts';
import {
  examples,
  failingWorkstreamsApi,
  fakeWorkstreamsApi,
  nth,
} from '../test/fakeWorkstreamsApi.ts';
import { WorkstreamView } from './WorkstreamView.tsx';

const ID = 'acme/rocket#1';
const example = examples.workstream;

function answering(change: Partial<Workstream>): WorkstreamsApi {
  return fakeWorkstreamsApi({ workstream: () => Promise.resolve({ ...example, ...change }) });
}

async function loaded(api: WorkstreamsApi = fakeWorkstreamsApi()) {
  render(<WorkstreamView api={api} id={ID} />);
  await screen.findByRole('region', { name: 'Data freshness' });
}

function region(name: string) {
  return within(screen.getByRole('region', { name }));
}

describe('loaded with the example', () => {
  test('the epic heads the page: title, GitHub link, progress, chips, and the way back', async () => {
    render(<WorkstreamView api={fakeWorkstreamsApi()} id={ID} />);
    expect(screen.getByRole('heading', { level: 1 })).toHaveTextContent('Workstream acme/rocket#1');
    expect(screen.getByRole('status')).toHaveTextContent('Loading workstream acme/rocket#1…');

    await screen.findByRole('region', { name: 'Data freshness' });
    expect(screen.getByRole('heading', { level: 1 })).toHaveTextContent('Epic: first flight');
    expect(screen.getByRole('link', { name: 'Overview' })).toHaveAttribute('href', '#/');
    const epic = region('Epic');
    expect(epic.getByRole('link', { name: ID })).toHaveAttribute(
      'href',
      'https://github.com/acme/rocket/issues/1',
    );
    expect(epic.getByRole('progressbar', { name: '1 of 4 issues done' })).toBeInTheDocument();
    expect(epic.getByText('1 blocked')).toBeInTheDocument();
  });

  test('its attention items, without naming the workstream again', async () => {
    await loaded();
    const attention = region('Attention');
    expect(
      within(attention.getByRole('list', { name: 'Needs you' }))
        .getAllByRole('listitem')
        .map((item) => item.textContent),
    ).toEqual(['Guidance loop acme/rocket#5Ready to merge', 'guidance-leadWaiting on you']);
    expect(attention.queryByRole('link', { name: ID })).toBeNull();
  });

  test('the issue count says what it counts: the issues under the epic, not the epic', async () => {
    await loaded();
    const issues = region('Issues');
    expect(issues.getByText('4 issues under the epic, 1 done')).toBeInTheDocument();
    expect(issues.getByRole('heading', { level: 2 })).toHaveTextContent(/^Issues$/);
    // The tree lists the epic and those four.
    expect(document.querySelectorAll('.tree .row-main')).toHaveLength(5);
  });

  test('the issue tree is nested under the epic, each issue with its state', async () => {
    await loaded();
    const tree = nth(region('Issues').getAllByRole('list'), 0);
    const [epic] = within(tree).getAllByRole('listitem');
    expect(epic?.parentElement).toBe(tree);
    const states = [...tree.querySelectorAll('.row-main')].map((row) => row.textContent);
    expect(states).toEqual([
      'Open Epic: first flight acme/rocket#1',
      'Done Design the guidance loop acme/rocket#2',
      'In review Build the guidance loop acme/rocket#3',
      'Blocked Flight test acme/rocket#4',
      'Ready to start Fuel line checks acme/launchpad#8',
    ]);
    // The children sit in a list inside the epic's item.
    const nested = within(nth(within(tree).getAllByRole('listitem'), 0)).getAllByRole('list');
    expect(nested.length).toBeGreaterThan(0);
  });

  test('every issue links to GitHub', async () => {
    await loaded();
    const issues = region('Issues');
    for (const [title, url] of [
      ['Epic: first flight', 'https://github.com/acme/rocket/issues/1'],
      ['Design the guidance loop', 'https://github.com/acme/rocket/issues/2'],
      ['Build the guidance loop', 'https://github.com/acme/rocket/issues/3'],
      ['Flight test', 'https://github.com/acme/rocket/issues/4'],
      ['Fuel line checks', 'https://github.com/acme/launchpad/issues/8'],
    ] as const) {
      expect(issues.getByRole('link', { name: title })).toHaveAttribute('href', url);
    }
  });

  test('an issue shows its labels, milestone, blockers, linked PR and session', async () => {
    await loaded();
    const issues = region('Issues');
    const build = issues.getByRole('link', { name: 'Build the guidance loop' }).closest('.row');
    expect(build).toHaveTextContent('kind:build, milestone First flight');
    expect(build).toHaveTextContent('PR acme/rocket#5 open, checks passing');
    expect(build).toHaveTextContent('Session guidance-lead, busy');
    expect(issues.getAllByRole('link', { name: 'acme/rocket#5' })[0]).toHaveAttribute(
      'href',
      'https://github.com/acme/rocket/pull/5',
    );

    const flight = issues.getByRole('link', { name: 'Flight test' }).closest('.row');
    expect(flight).toHaveTextContent('Blocked by acme/rocket#3 still open');
    expect(issues.getByRole('link', { name: 'acme/rocket#3' })).toHaveAttribute(
      'href',
      'https://github.com/acme/rocket/issues/3',
    );

    const design = issues.getByRole('link', { name: 'Design the guidance loop' }).closest('.row');
    expect(design).toHaveTextContent('PR acme/rocket#6 merged, checks passing');
  });

  test('then its pull requests, sessions and milestones', async () => {
    await loaded();
    const pulls = region('Pull requests');
    expect(pulls.getByRole('link', { name: 'Guidance loop' })).toHaveAttribute(
      'href',
      'https://github.com/acme/rocket/pull/5',
    );
    expect(pulls.getByRole('link', { name: 'Guidance design notes' })).toHaveAttribute(
      'href',
      'https://github.com/acme/rocket/pull/6',
    );
    expect(pulls.getByText('Merged')).toBeInTheDocument();
    expect(pulls.queryByRole('link', { name: ID })).toBeNull();

    const sessions = region('Sessions');
    expect(
      sessions.getAllByRole('listitem').filter((item) => item.querySelector('.row')),
    ).toHaveLength(3);
    expect(sessions.getByText('survey-fuel-lines')).toBeInTheDocument();
    expect(sessions.getByText('1 approval pending')).toBeInTheDocument();

    const milestones = region('Milestones');
    expect(milestones.getByRole('link', { name: 'First flight' })).toHaveAttribute(
      'href',
      'https://github.com/acme/rocket/milestone/1',
    );
  });

  test('nothing to press changes data: a button only shows or hides a group of attention items', async () => {
    await loaded();
    const buttons = screen.getAllByRole('button');
    expect(buttons.map((button) => button.textContent)).toEqual([
      'Session failed 1',
      'Ready to start 1',
    ]);
    for (const button of buttons) {
      expect(button).toHaveAttribute('type', 'button');
      expect(button).toHaveAttribute('aria-expanded', 'true');
    }
    expect(region('Attention').queryByRole('status')).toBeNull();
  });
});

describe('what the example does not show', () => {
  test('closed for another reason, a closed blocker, and links to things outside the answer', async () => {
    const { children } = example.tree;
    const [done, build, flight] = [nth(children, 0), nth(children, 1), nth(children, 2)];
    const tree = {
      ...example.tree,
      children: [
        { ...done, state_reason: 'not_planned' as const },
        { ...done, ref: 'acme/rocket#20', state_reason: 'duplicate' as const },
        { ...done, ref: 'acme/rocket#21', state_reason: null },
        {
          ...build,
          labels: [],
          milestone: null,
          pulls: ['acme/elsewhere#3'],
          sessions: ['99999999-9999-4999-8999-999999999999'],
        },
        {
          ...flight,
          blocked_by: [
            { ref: 'acme/rocket#2', open: false },
            { ref: 'acme/elsewhere#1', open: true },
          ],
        },
      ],
    };
    await loaded(answering({ tree }));
    const states = [...document.querySelectorAll('.tree .row-main')].map((row) =>
      row.textContent.replace(/ .*/, ''),
    );
    expect(states).toEqual(['Open', 'Not', 'Duplicate', 'Done', 'Open', 'Blocked']);

    const issues = region('Issues');
    const build2 = issues.getByRole('link', { name: 'Build the guidance loop' }).closest('.row');
    expect(build2).toHaveTextContent('PR acme/elsewhere#3');
    expect(build2).toHaveTextContent('Session 99999999');
    expect(build2?.querySelector('.row-meta')).toBeNull();
    expect(issues.queryByRole('link', { name: 'acme/elsewhere#3' })).toBeNull();

    const flight2 = issues.getByRole('link', { name: 'Flight test' }).closest('.row');
    expect(flight2).toHaveTextContent('Blocked by acme/rocket#2 closed');
    expect(flight2).toHaveTextContent('Blocked by acme/elsewhere#1 still open');
    expect(issues.queryByRole('link', { name: 'acme/elsewhere#1' })).toBeNull();
  });

  test('a milestone alone, without labels, is still shown on its issue', async () => {
    const build = nth(example.tree.children, 1);
    const tree = { ...example.tree, children: [{ ...build, labels: [] }] };
    await loaded(answering({ tree }));
    expect(region('Issues').getByText('milestone First flight')).toBeInTheDocument();
  });

  test('no PRs, sessions or milestones: each says so, and milestones are left out', async () => {
    await loaded(answering({ pulls: [], sessions: [], milestones: [], attention: [] }));
    expect(
      screen.getByText('No pull request closes an issue of this workstream.'),
    ).toBeInTheDocument();
    // The sessions source is partial in the example: an empty list is not taken as the truth.
    expect(
      screen.getByText(
        'No session is attached to this workstream. But Sessions data is partial, so this may not be all.',
      ),
    ).toBeInTheDocument();
    expect(screen.queryByRole('region', { name: 'Milestones' })).toBeNull();
    expect(
      screen.getByText(
        'Nothing needs you right now. But Sessions data is partial, so this may not be all.',
      ),
    ).toBeInTheDocument();
  });
});

describe('failures', () => {
  test('what is not a workstream is said as that, with the way back', async () => {
    render(<WorkstreamView api={fakeWorkstreamsApi()} id="acme/launchpad#7" />);
    const alert = await screen.findByRole('alert');
    expect(alert).toHaveTextContent('Could not load workstream acme/launchpad#7');
    expect(alert).toHaveTextContent(
      'acme/launchpad#7 is not a workstream: it may be closed, or have no sub-issues any more.',
    );
    expect(screen.getByRole('link', { name: 'Overview' })).toHaveAttribute('href', '#/');
  });

  test('an unreadable snapshot is an alert, never an empty workstream', async () => {
    render(<WorkstreamView api={failingWorkstreamsApi(new HttpError('/x', 503))} id={ID} />);
    expect(await screen.findByRole('alert')).toHaveTextContent('HTTP 503');
    expect(screen.queryByRole('region', { name: 'Issues' })).toBeNull();
  });
});
