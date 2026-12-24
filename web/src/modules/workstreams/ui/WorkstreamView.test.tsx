import { render, screen, within } from '@testing-library/react';
import { describe, expect, test } from 'vitest';

import { HttpError } from '../../../common/errors.ts';
import type { Workstream } from '../domain/schemas.ts';
import type { WorkstreamsApi } from '../ports/WorkstreamsApi.ts';
import { NotAWorkstreamError } from '../ports/WorkstreamsApi.ts';
import {
  exampleItem,
  examples,
  failingWorkstreamsApi,
  fakeWorkstreamsApi,
  nth,
} from '../test/fakeWorkstreamsApi.ts';
import { watchWrites } from '../test/readOnly.ts';
import { WorkstreamView } from './WorkstreamView.tsx';

const ID = 'acme/rocket#1';
const example = examples.workstream;

/** The example's GitHub freshness: current and complete. */
function nthGithub() {
  const { github } = example.freshness;
  if (github === null) {
    throw new Error('the example has a GitHub snapshot');
  }
  return github;
}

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
        .getAllByRole('heading', { level: 4 })
        .map((heading) => heading.textContent),
    ).toEqual(['Ready to merge 1', 'Waiting on you 1']);
    expect(
      [...document.querySelectorAll('.attention--act .row')].map((item) => item.textContent),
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
    expect(
      pulls.getByRole('link', { name: 'Pad-side notes for the guidance design' }),
    ).toHaveAttribute('href', 'https://github.com/acme/launchpad/pull/10');
    expect(pulls.getAllByText('Merged')).toHaveLength(2);
    expect(pulls.queryByRole('link', { name: ID })).toBeNull();

    const sessions = region('Sessions');
    expect(
      sessions.getAllByRole('listitem').filter((item) => item.querySelector('.row')),
    ).toHaveLength(3);
    expect(sessions.getByText('survey-fuel-lines')).toBeInTheDocument();
    // Each says which evidence attached it to this workstream (D6).
    const evidence = (name: string) => sessions.getByText(name).closest('.row');
    expect(evidence('survey-fuel-lines')).toHaveTextContent('attached by an attach rule');
    expect(evidence('guidance-lead')).toHaveTextContent(
      'acme/rocket on feat/guidance-loop, attached by the pull request on its branch',
    );
    expect(evidence('guidance-tests')).toHaveTextContent('attached through its parent');
    expect(sessions.getByText('1 approval pending')).toBeInTheDocument();

    const milestones = region('Milestones');
    expect(milestones.getByRole('link', { name: 'First flight' })).toHaveAttribute(
      'href',
      'https://github.com/acme/rocket/milestone/1',
    );
  });

  test('nothing to press changes data: a button only shows or hides a group of attention items', async () => {
    const watch = watchWrites(fakeWorkstreamsApi());
    await loaded(watch.api);
    const buttons = screen.getAllByRole('button');
    expect(buttons.map((button) => button.textContent)).toEqual([
      'Ready to merge 1',
      'Waiting on you 1',
      'Session failed 1',
      'Ready to start 1',
    ]);
    for (const button of buttons) {
      expect(button).toHaveAttribute('type', 'button');
      expect(button).toHaveAttribute('aria-expanded', 'true');
    }
    expect(region('Attention').queryByRole('status')).toBeNull();
    expect(document.querySelector('form, input, select, textarea')).toBeNull();
    // Pressed, all four of them: the page asked for its one read and sent nothing.
    const pressed = await watch.pressEverything();
    expect(pressed).toMatchObject({ buttons: 4, filters: 0 });
    expect(pressed.links).toBeGreaterThan(0);
    watch.expectOnlyReads();
  });
});

describe('what the example does not show', () => {
  test('closed for another reason, a closed blocker, and links to things outside the answer', async () => {
    const { children } = example.tree;
    const done = exampleItem(children, 'acme/rocket#2');
    const build = exampleItem(children, 'acme/rocket#3');
    const flight = exampleItem(children, 'acme/rocket#4');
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
    const build = exampleItem(example.tree.children, 'acme/rocket#3');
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

describe('a tree the snapshot does not hold whole', () => {
  test('the gap is said under Issues and on the bar, never 0 of 0 alone', async () => {
    const lacking = {
      ...example.workstream,
      progress: { total: 0, completed: 0, missing: 3 },
    };
    await loaded(answering({ workstream: lacking }));
    expect(
      region('Epic').getByRole('progressbar', {
        name: 'Progress not known: 3 sub-issues not in the snapshot',
      }),
    ).toBeInTheDocument();
    expect(
      region('Issues').getByText(
        '0 issues under the epic, 0 done. GitHub counts 3 more sub-issues that are not in the snapshot, so this is not the whole tree.',
      ),
    ).toBeInTheDocument();
  });

  test('with no gap nothing is added', async () => {
    await loaded();
    expect(region('Issues').getByText('4 issues under the epic, 1 done')).toBeInTheDocument();
  });
});

describe('failures', () => {
  test('what is not a workstream is said as that, with the way back', async () => {
    // The fake's 404 carries the example's freshness: GitHub is current and complete there.
    render(<WorkstreamView api={fakeWorkstreamsApi()} id="acme/launchpad#7" />);
    const alert = await screen.findByRole('alert');
    expect(alert).toHaveTextContent('Could not load workstream acme/launchpad#7');
    expect(alert).toHaveTextContent(
      'acme/launchpad#7 is not a workstream: it may be closed, or have no sub-issues any more.',
    );
    expect(alert).not.toHaveTextContent('may still be one');
    expect(screen.getByRole('link', { name: 'Overview' })).toHaveAttribute('href', '#/');
  });

  test.each([
    ['GitHub has never reported', null],
    ['GitHub data is partial', { ...nthGithub(), complete: false }],
    ['GitHub data is stale', { ...nthGithub(), stale: true }],
  ])('a 404 while %s is not said as "not a workstream"', async (doubt, github) => {
    const freshness = { ...example.freshness, github };
    const api = fakeWorkstreamsApi({
      workstream: () => Promise.reject(new NotAWorkstreamError('/x', freshness)),
    });
    render(<WorkstreamView api={api} id={ID} />);
    const alert = await screen.findByRole('alert');
    expect(alert).toHaveTextContent(
      `${ID} is not among the workstreams the app holds. But ${doubt}, so it may still be one: collect GitHub again to know.`,
    );
    expect(alert).not.toHaveTextContent('it may be closed');
  });

  test('a 404 with no freshness is only what it is: nothing at this address', async () => {
    render(<WorkstreamView api={failingWorkstreamsApi(new HttpError('/x', 404))} id={ID} />);
    const alert = await screen.findByRole('alert');
    expect(alert).toHaveTextContent('Nothing is at this address (HTTP 404).');
    expect(alert).not.toHaveTextContent('is not a workstream');
  });

  test('an unreadable snapshot is an alert, never an empty workstream', async () => {
    render(<WorkstreamView api={failingWorkstreamsApi(new HttpError('/x', 503))} id={ID} />);
    expect(await screen.findByRole('alert')).toHaveTextContent('HTTP 503');
    expect(screen.queryByRole('region', { name: 'Issues' })).toBeNull();
  });
});
