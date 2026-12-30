import { describe, expect, test } from 'vitest';

import type { SourceFreshness } from './schemas.ts';
import {
  EVERYTHING,
  attentionRepo,
  emptyText,
  groupByRule,
  inScope,
  isScoped,
  scopeChoices,
  scopeOf,
  toggleScope,
} from './rules.ts';

const issue = { ref: 'acme/rocket#5', workstream: null };
const elsewhere = { ref: 'globex/orbit#7', workstream: 'acme/rocket#1' };
const crew = { ref: 'session:1111', workstream: 'acme/rocket#1' };
const loose = { ref: 'session:acme/rocket#9', workstream: null };
const source = { ref: 'source:github', workstream: null };

describe('the repo an attention item belongs to', () => {
  test("an issue's or a PR's own, whatever workstream it is in", () => {
    expect(attentionRepo(issue)).toBe('acme/rocket');
    expect(attentionRepo(elsewhere)).toBe('globex/orbit');
  });

  test("a session's is its workstream's", () => {
    expect(attentionRepo(crew)).toBe('acme/rocket');
  });

  test('a source and a session in no workstream have none, whatever the id looks like', () => {
    expect(attentionRepo(source)).toBeNull();
    expect(attentionRepo(loose)).toBeNull();
  });
});

describe('a scope', () => {
  test('is only names shaped like an owner or a repo, each once, in order', () => {
    expect(
      scopeOf(['globex', 'acme', 'globex', '', 'a/b', 'a b'], ['b/c', 'a/b', 'a', 'a/b/c']),
    ).toEqual({ owners: ['acme', 'globex'], repos: ['a/b', 'b/c'] });
    expect(isScoped(EVERYTHING)).toBe(false);
    expect(isScoped(scopeOf(['acme'], []))).toBe(true);
    expect(isScoped(scopeOf([], ['acme/rocket']))).toBe(true);
  });

  test('a name is added when it is not there and taken out when it is', () => {
    const one = toggleScope(EVERYTHING, 'owners', 'globex');
    expect(one).toEqual({ owners: ['globex'], repos: [] });
    const two = toggleScope(toggleScope(one, 'owners', 'acme'), 'repos', 'acme/rocket');
    expect(two).toEqual({ owners: ['acme', 'globex'], repos: ['acme/rocket'] });
    expect(toggleScope(two, 'owners', 'globex')).toEqual({
      owners: ['acme'],
      repos: ['acme/rocket'],
    });
    expect(toggleScope(two, 'repos', 'acme/rocket')).toEqual({
      owners: ['acme', 'globex'],
      repos: [],
    });
  });

  test('no scope shows everything', () => {
    for (const item of [issue, elsewhere, crew, loose, source]) {
      expect(inScope(item, EVERYTHING)).toBe(true);
    }
  });

  test('shows what is in a chosen repo or under a chosen owner', () => {
    const repo = scopeOf([], ['acme/rocket']);
    expect(inScope(issue, repo)).toBe(true);
    expect(inScope(crew, repo)).toBe(true);
    expect(inScope(elsewhere, repo)).toBe(false);
    const owner = scopeOf(['globex'], []);
    expect(inScope(elsewhere, owner)).toBe(true);
    expect(inScope(issue, owner)).toBe(false);
    // An owner is a whole name: `acme` does not choose `acme-labs`.
    expect(inScope({ ref: 'acme-labs/rocket#1', workstream: null }, scopeOf(['acme'], []))).toBe(
      false,
    );
  });

  test('never hides an item that names no repo', () => {
    const scope = scopeOf(['globex'], ['hooli/nowhere']);
    expect(inScope(source, scope)).toBe(true);
    expect(inScope(loose, scope)).toBe(true);
  });

  test('the choices are the owners and repos the items name, counted, with what is chosen', () => {
    const items = [issue, elsewhere, crew, loose, source];
    expect(scopeChoices(items, EVERYTHING)).toEqual({
      owners: [
        { name: 'acme', count: 2, chosen: false },
        { name: 'globex', count: 1, chosen: false },
      ],
      repos: [
        { name: 'acme/rocket', count: 2, chosen: false },
        { name: 'globex/orbit', count: 1, chosen: false },
      ],
    });
    // What is chosen is always a choice, so it can be taken off, even when no item has it.
    expect(scopeChoices(items, scopeOf(['hooli', 'acme'], ['hooli/nowhere']))).toEqual({
      owners: [
        { name: 'acme', count: 2, chosen: true },
        { name: 'globex', count: 1, chosen: false },
        { name: 'hooli', count: 0, chosen: true },
      ],
      repos: [
        { name: 'acme/rocket', count: 2, chosen: false },
        { name: 'globex/orbit', count: 1, chosen: false },
        { name: 'hooli/nowhere', count: 0, chosen: true },
      ],
    });
    expect(scopeChoices([source, loose], EVERYTHING)).toEqual({ owners: [], repos: [] });
  });
});

test("items are grouped per rule in the rules' order, each group keeping the order they came in", () => {
  const items = [
    { rule: 'issue-orphan', n: 1 },
    { rule: 'partial-source', n: 2 },
    { rule: 'issue-orphan', n: 3 },
    { rule: 'session-failed', n: 4 },
  ] as const;
  expect(groupByRule(items)).toEqual([
    { rule: 'partial-source', items: [items[1]] },
    { rule: 'session-failed', items: [items[3]] },
    { rule: 'issue-orphan', items: [items[0], items[2]] },
  ]);
  expect(groupByRule([])).toEqual([]);
});

describe('an empty list on a page that is not refreshed', () => {
  const current: SourceFreshness = {
    collected_at: '2026-01-01T12:00:00Z',
    age_s: 60,
    stale: false,
    stale_after_s: 900,
    complete: true,
    errors: [],
  };

  test('is never called empty outright, even when every source was current', () => {
    const healthy = { github: current, sessions: current, system: null };
    expect(emptyText('None.', healthy, ['github', 'sessions'], true)).toBe('None.');
    expect(emptyText('None.', healthy, ['github', 'sessions'], false)).toBe(
      'None. But this page is not refreshed, so this may not be all.',
    );
  });

  test('says so beside what its sources already could not vouch for', () => {
    const stale = { ...current, stale: true };
    expect(
      emptyText('None.', { github: stale, sessions: null, system: null }, ['github'], false),
    ).toBe(
      'None. But this page is not refreshed and GitHub data is stale, so this may not be all.',
    );
  });
});
