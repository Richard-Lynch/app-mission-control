// The attention list (U2): what needs the reader, in full, above what is only worth a look, which
// is folded into one group per rule so that a long backlog never stands between the reader and
// what needs them. On the overview it can be scoped to chosen owners or repos; the scope is in the
// URL (route.ts), so a scoped overview can be reloaded or bookmarked.
//
// Nothing here changes data. A group's button only shows or hides its rows, and a scope choice is
// a link to the same view under another scope.
import { useContext, useId, useState } from 'react';

import type { Scope, ScopeChoice } from '../domain/rules.ts';
import {
  attentionRepo,
  emptyText,
  groupByRule,
  inScope,
  isScoped,
  plural,
  scopeChoices,
  toggleScope,
} from '../domain/rules.ts';
import type { AttentionItem, AttentionRule, Freshness, Severity } from '../domain/schemas.ts';
import { SOURCES } from '../domain/schemas.ts';
import type { Shape } from './parts.tsx';
import { Mark, Out, Section } from './parts.tsx';
import { Refreshed } from './refreshed.ts';
import { OVERVIEW_HREF, overviewHref, sessionsHref, workstreamHref } from './route.ts';

const RULES: Record<AttentionRule, string> = {
  'stale-source': 'No fresh data',
  'partial-source': 'Partial data',
  'pr-failing': 'Checks failing',
  'pr-ready': 'Ready to merge',
  'session-waiting': 'Waiting on you',
  'session-failed': 'Session failed',
  'issue-ready': 'Ready to start',
  'issue-orphan': 'In no workstream',
};

const SEVERITIES: Record<Severity, { title: string; shape: Shape }> = {
  act: { title: 'Needs you', shape: 'alert' },
  watch: { title: 'Worth a look', shape: 'ring' },
};

/**
 * A watch-level group that first appears with at most this many items starts open: folding two
 * rows away saves no room and costs a press. A longer one starts folded, behind its count.
 */
export const OPEN_UP_TO = 5;

function AttentionSubject({ item }: { item: AttentionItem }) {
  if (item.url !== null) {
    return (
      <>
        <Out href={item.url}>{item.title}</Out> <span className="ref">{item.ref}</span>
      </>
    );
  }
  if (item.ref.startsWith('session:')) {
    return <a href={sessionsHref()}>{item.title}</a>;
  }
  if (item.ref.startsWith('source:')) {
    return <span>{item.title} collector</span>;
  }
  // An issue or a PR with no URL: named as what it is, with nothing to follow.
  return (
    <>
      <span>{item.title}</span> <span className="ref">{item.ref}</span>
    </>
  );
}

function Rows({
  label,
  items,
  inWorkstream,
  id,
}: {
  label: string;
  items: readonly AttentionItem[];
  inWorkstream: boolean;
  id?: string;
}) {
  return (
    <ul id={id} className="rows" aria-label={label}>
      {items.map((item) => (
        <li key={`${item.rule} ${item.ref}`} className={`row row--${item.severity}`}>
          <p className="row-main">
            <AttentionSubject item={item} />
          </p>
          <p className="row-meta">
            <strong>{RULES[item.rule]}</strong>
            {!inWorkstream && item.workstream !== null && (
              <>
                {' in '}
                <a href={workstreamHref(item.workstream)}>{item.workstream}</a>
              </>
            )}
          </p>
        </li>
      ))}
    </ul>
  );
}

/** One rule's watch-level items behind their count. Its rows are only rendered while it is open. */
function Group({
  rule,
  items,
  inWorkstream,
}: {
  rule: AttentionRule;
  items: readonly AttentionItem[];
  inWorkstream: boolean;
}) {
  // Decided once, by the group's size when it first appears (under each scope: see its key).
  // After that only a press changes it, whatever the next poll counts: a group being read never
  // folds itself, and none springs open.
  const [open, setOpen] = useState(() => items.length <= OPEN_UP_TO);
  const id = useId();
  return (
    <li className="group">
      <h4>
        <button
          type="button"
          className="fold"
          aria-expanded={open}
          aria-controls={open ? id : undefined}
          onClick={() => {
            setOpen(!open);
          }}
        >
          {RULES[rule]} <span className="count">{items.length}</span>
        </button>
      </h4>
      {open && <Rows id={id} label={RULES[rule]} items={items} inWorkstream={inWorkstream} />}
    </li>
  );
}

function Choices({
  title,
  kind,
  choices,
  scope,
}: {
  title: string;
  kind: keyof Scope;
  choices: readonly ScopeChoice[];
  scope: Scope;
}) {
  return (
    choices.length > 0 && (
      <ul className="picks" aria-label={title}>
        {choices.map(({ name, count, chosen }) => (
          <li key={name}>
            {/* A link, not a checkbox: choosing is going to the same view under another scope. */}
            <a
              className="pick"
              href={overviewHref(toggleScope(scope, kind, name))}
              aria-current={chosen ? 'true' : undefined}
            >
              {chosen && <Mark shape="check" />}
              {name} <span className="count">{count}</span>
            </a>
          </li>
        ))}
      </ul>
    )
  );
}

function needsReader(items: readonly AttentionItem[]): number {
  return items.filter((item) => item.severity === 'act').length;
}

/**
 * What the list is scoped to, in words, with how many items that need the reader the scope leaves
 * out, and the owners and repos to scope it to, on demand.
 */
function ScopeBar({
  items,
  shown,
  scope,
}: {
  items: readonly AttentionItem[];
  shown: readonly AttentionItem[];
  scope: Scope;
}) {
  const [open, setOpen] = useState(false);
  const id = useId();
  const scoped = isScoped(scope);
  const { owners, repos } = scopeChoices(items, scope);
  if (owners.length === 0 && repos.length === 0) {
    // No item names a repo and none is chosen: there is nothing to scope to.
    return null;
  }
  const unplaced = shown.filter((item) => attentionRepo(item) === null).length;
  // What needs the reader and is not shown: a scope narrows the list, never what is known of it.
  const outside = needsReader(items) - needsReader(shown);
  return (
    <div className="scope">
      <p className="tally" role="status">
        {scoped ? (
          <>
            Showing {shown.length} of {plural(items.length, 'item')}, scoped to{' '}
            {[...scope.owners, ...scope.repos].join(', ')}.
            {outside > 0 && (
              <>
                {' '}
                <strong className="outside">
                  <Mark shape={SEVERITIES.act.shape} />
                  {outside === 1
                    ? '1 that needs you is outside this scope.'
                    : `${String(outside)} that need you are outside this scope.`}
                </strong>
              </>
            )}
            {unplaced > 0 &&
              ` ${plural(unplaced, 'item names', 'items name')} no repo, so no scope hides ${unplaced === 1 ? 'it' : 'them'}.`}{' '}
            <a href={OVERVIEW_HREF}>Show everything</a>
          </>
        ) : (
          <>Showing all {plural(items.length, 'item')}, from every owner and repo.</>
        )}
      </p>
      <button
        type="button"
        className="fold"
        aria-expanded={open}
        aria-controls={open ? id : undefined}
        onClick={() => {
          setOpen(!open);
        }}
      >
        Scope to owners or repos
      </button>
      {open && (
        <div id={id} className="scope-picks">
          <Choices title="Owners" kind="owners" choices={owners} scope={scope} />
          <Choices title="Repos" kind="repos" choices={repos} scope={scope} />
        </div>
      )}
    </div>
  );
}

/**
 * The attention list: what needs the reader (`act`) always above what is only worth a look
 * (`watch`), whatever order the items arrive in. Every `act` item is listed; the `watch` items are
 * grouped per rule, each group behind its count.
 */
export function Attention({
  items,
  freshness,
  inWorkstream = false,
  scope,
}: {
  items: readonly AttentionItem[];
  freshness: Freshness;
  /** On a workstream's own page, where naming the workstream again says nothing. */
  inWorkstream?: boolean;
  /** The owners and repos to show; given on the overview, where the list can be scoped. */
  scope?: Scope | undefined;
}) {
  const refreshed = useContext(Refreshed);
  const shown = scope === undefined ? items : items.filter((item) => inScope(item, scope));
  const act = shown.filter((item) => item.severity === 'act');
  const watch = groupByRule(shown.filter((item) => item.severity === 'watch'));
  const scopeKey = scope === undefined ? '' : [...scope.owners, '', ...scope.repos].join(' ');
  return (
    <Section title="Attention" count={shown.length}>
      {scope !== undefined && <ScopeBar items={items} shown={shown} scope={scope} />}
      {shown.length === 0 && (
        <p className="empty">
          {emptyText(
            items.length === 0
              ? 'Nothing needs you right now.'
              : 'Nothing in this scope needs you right now.',
            freshness,
            SOURCES,
            refreshed,
          )}
        </p>
      )}
      {act.length > 0 && (
        <div className="attention attention--act">
          <h3>
            <Mark shape={SEVERITIES.act.shape} />
            {SEVERITIES.act.title} <span className="count">{act.length}</span>
          </h3>
          <Rows label={SEVERITIES.act.title} items={act} inWorkstream={inWorkstream} />
        </div>
      )}
      {watch.length > 0 && (
        <div className="attention attention--watch">
          <h3>
            <Mark shape={SEVERITIES.watch.shape} />
            {SEVERITIES.watch.title} <span className="count">{shown.length - act.length}</span>
          </h3>
          <ul className="groups" aria-label={SEVERITIES.watch.title}>
            {watch.map((group) => (
              <Group
                // By the scope too: under another scope it is another list, so its groups
                // start by their size again and none is left open with what was not asked for.
                key={`${group.rule} ${scopeKey}`}
                rule={group.rule}
                items={group.items}
                inWorkstream={inWorkstream}
              />
            ))}
          </ul>
        </div>
      )}
    </Section>
  );
}
