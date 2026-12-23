// An invented overview with a real backlog's shape, for the tests (never the app): 1,200 attention
// items, 100 that need the reader and 1,100 that are only worth a look, over three invented owners.
import { Overview } from '../domain/schemas.ts';
import type { AttentionItem } from '../domain/schemas.ts';
import { examples } from './fakeWorkstreamsApi.ts';

const WORKSTREAM = 'acme/rocket#1';

function numbered(count: number, item: (n: number) => AttentionItem): AttentionItem[] {
  return Array.from({ length: count }, (_, index) => item(index + 1));
}

function onGithub(
  rule: AttentionItem['rule'],
  severity: AttentionItem['severity'],
  repo: string,
  kind: 'issues' | 'pull',
  workstream: string | null,
  first: number,
): (n: number) => AttentionItem {
  return (n) => ({
    rule,
    severity,
    title: `${rule} ${repo} ${String(n)}`,
    ref: `${repo}#${String(first + n)}`,
    url: `https://github.com/${repo}/${kind}/${String(first + n)}`,
    workstream,
  });
}

function session(
  rule: AttentionItem['rule'],
  severity: AttentionItem['severity'],
  workstream: string | null,
): (n: number) => AttentionItem {
  return (n) => ({
    rule,
    severity,
    title: `${rule}-${workstream === null ? 'loose' : 'crew'}-${String(n)}`,
    ref: `session:${rule}-${workstream ?? 'none'}-${String(n)}`,
    url: null,
    workstream,
  });
}

/** What needs the reader: 100 items. 70 name a repo, 10 are placed by their workstream, 20 are not placed. */
export const bigAct: AttentionItem[] = [
  {
    rule: 'stale-source',
    severity: 'act',
    title: 'github',
    ref: 'source:github',
    url: null,
    workstream: null,
  },
  ...numbered(40, onGithub('pr-failing', 'act', 'acme/rocket', 'pull', WORKSTREAM, 1000)),
  ...numbered(30, onGithub('pr-ready', 'act', 'globex/orbit', 'pull', null, 1000)),
  ...numbered(10, session('session-waiting', 'act', WORKSTREAM)),
  ...numbered(19, session('session-waiting', 'act', null)),
];

/** What is only worth a look: 1,100 items, 900 of them open issues in no workstream. */
export const bigWatch: AttentionItem[] = [
  {
    rule: 'partial-source',
    severity: 'watch',
    title: 'sessions',
    ref: 'source:sessions',
    url: null,
    workstream: null,
  },
  ...numbered(49, session('session-failed', 'watch', null)),
  ...numbered(150, onGithub('issue-ready', 'watch', 'acme/rocket', 'issues', WORKSTREAM, 2000)),
  ...numbered(500, onGithub('issue-orphan', 'watch', 'acme/launchpad', 'issues', null, 3000)),
  ...numbered(300, onGithub('issue-orphan', 'watch', 'globex/orbit', 'issues', null, 3000)),
  ...numbered(100, onGithub('issue-orphan', 'watch', 'initech/depot', 'issues', null, 3000)),
];

/** The example overview with the backlog as its attention, as the API orders it: act first. */
export const bigOverview = Overview.parse({
  ...examples.overview,
  counts: {
    ...examples.overview.counts,
    attention_act: bigAct.length,
    attention_watch: bigWatch.length,
  },
  attention: [...bigAct, ...bigWatch],
});
