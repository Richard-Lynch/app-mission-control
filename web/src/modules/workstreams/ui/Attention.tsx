// The attention list (U2): what needs the reader above what is only worth a look, each grouped per
// rule. A long group of what needs the reader shows its first rows and folds the rest; a long
// group of what is only worth a look is one line behind its count, so that a backlog never stands
// between the reader and what needs them, nor between them and the workstreams (W1, W10). On the
// overview the list can be scoped to chosen owners or repos and filtered by rule; both are in the
// URL (route.ts), with the folds, so the overview as the reader left it can be reloaded or linked.
//
// Nothing here changes data. A group's button only shows or hides its rows, a scope choice is
// a link to the same view under another scope, and the rule filter writes the address.
import { useContext } from 'react';

import { FOLD_OVER, RULE_FILTER, chosenFrom, filterRows } from '../domain/filters.ts';
import type { Scope, ScopeChoice } from '../domain/rules.ts';
import {
  RULE_TITLES,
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
import { AttentionRule as AttentionRules, SOURCES } from '../domain/schemas.ts';
import { Choose } from './Filters.tsx';
import { FoldButton, FoldedRows } from './Fold.tsx';
import { useFold, useShown } from './folds.ts';
import type { Shape } from './parts.tsx';
import { Mark, Out, Section } from './parts.tsx';
import { Refreshed } from './refreshed.ts';
import {
  OVERVIEW_HREF,
  filterHref,
  go,
  queryOf,
  scopeHref,
  sessionsHref,
  useHash,
  workstreamHref,
} from './route.ts';

const RULES = RULE_TITLES;

const SEVERITIES: Record<Severity, { title: string; shape: Shape }> = {
  act: { title: 'Needs you', shape: 'alert' },
  watch: { title: 'Worth a look', shape: 'ring' },
};

/**
 * A group that first appears with at most this many items starts open: folding two rows away
 * saves no room and costs a press. A longer one starts folded: behind its count when it is only
 * worth a look, to its first rows when it needs the reader.
 */
export const OPEN_UP_TO = FOLD_OVER;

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
  // Decided once, by the group's size when it first appears (under each scope and rule: see its
  // key). After that only a press changes it, whatever the next poll counts: a group being read
  // never folds itself, and none springs open. The press is in the address (Fold.tsx).
  const fold = useFold(rule, items.length <= OPEN_UP_TO);
  return (
    <li className="group">
      <h4>
        <FoldButton fold={fold}>
          {RULES[rule]} <span className="count">{items.length}</span>
        </FoldButton>
      </h4>
      {fold.open && (
        <Rows id={fold.panel} label={RULES[rule]} items={items} inWorkstream={inWorkstream} />
      )}
    </li>
  );
}

/**
 * One rule's items that need the reader: all of a short group, the first rows of a long one with
 * the rest behind one button that counts them (W10).
 */
function ActGroup({
  rule,
  items,
  inWorkstream,
}: {
  rule: AttentionRule;
  items: readonly AttentionItem[];
  inWorkstream: boolean;
}) {
  return (
    <li className="group">
      <h4>
        {RULES[rule]} <span className="count">{items.length}</span>
      </h4>
      <FoldedRows id={rule} title={RULES[rule]} items={items}>
        {(shown, panel) => (
          <Rows id={panel} label={RULES[rule]} items={shown} inWorkstream={inWorkstream} />
        )}
      </FoldedRows>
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
  const hash = useHash();
  return (
    choices.length > 0 && (
      <ul className="picks" aria-label={title}>
        {choices.map(({ name, count, chosen }) => (
          <li key={name}>
            {/* A link, not a checkbox: choosing is going to the same view under another scope. */}
            <a
              className="pick"
              href={scopeHref(hash, toggleScope(scope, kind, name))}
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
 * What the list is narrowed to, in words: the scope, with how many items that need the reader it
 * leaves out, and the rule; then the rule to filter by, and the owners and repos to scope it to,
 * on demand.
 */
function ScopeBar({
  items,
  inScope: scopedItems,
  shown,
  scope,
  rule,
}: {
  items: readonly AttentionItem[];
  /** The items under the scope, before the rule filter. */
  inScope: readonly AttentionItem[];
  shown: readonly AttentionItem[];
  scope: Scope;
  /** The rule the list is filtered by, or null. */
  rule: string | null;
}) {
  const fold = useShown('scope');
  const scoped = isScoped(scope);
  const { owners, repos } = scopeChoices(items, scope);
  const rules = RULE_FILTER.options(items);
  const placed = owners.length > 0 || repos.length > 0;
  if (!placed && rule === null && rules.length < 2) {
    // No item names a repo and none is chosen, and there are no two rules to tell apart: there
    // is nothing to narrow the list to.
    return null;
  }
  const unplaced = shown.filter((item) => attentionRepo(item) === null).length;
  // What needs the reader and the scope leaves out: a scope narrows the list, never what is
  // known of it.
  const outside = needsReader(items) - needsReader(scopedItems);
  const named = AttentionRules.options.find((option) => option === rule);
  const ruleWords = named === undefined ? '' : `under the rule ${RULES[named]}`;
  return (
    <div className="scope">
      <p className="tally" role="status">
        {scoped || rule !== null ? (
          <>
            Showing {shown.length} of {plural(items.length, 'item')},{' '}
            {scoped && `scoped to ${[...scope.owners, ...scope.repos].join(', ')}`}
            {scoped && rule !== null && ', '}
            {ruleWords}.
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
      {(rules.length > 1 || rule !== null) && (
        <div className="filters" role="group" aria-label="Filters">
          <Choose
            label={RULE_FILTER.label}
            any={RULE_FILTER.any}
            value={rule}
            options={rules}
            missing="no item has it"
            onChoose={(value) => {
              go(filterHref(window.location.hash, RULE_FILTER.param, value));
            }}
          />
        </div>
      )}
      {placed && (
        <>
          <FoldButton fold={fold}>Scope to owners or repos</FoldButton>
          {fold.open && (
            <div id={fold.panel} className="scope-picks">
              <Choices title="Owners" kind="owners" choices={owners} scope={scope} />
              <Choices title="Repos" kind="repos" choices={repos} scope={scope} />
            </div>
          )}
        </>
      )}
    </div>
  );
}

/**
 * The attention list: what needs the reader (`act`) always above what is only worth a look
 * (`watch`), whatever order the items arrive in, each grouped per rule. A group of `act` items
 * shows its first rows at least; a group of `watch` items is behind its count.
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
  const hash = useHash();
  const scoped = scope === undefined ? items : items.filter((item) => inScope(item, scope));
  // The rule filter is the overview's, with the scope: a workstream's own list is short.
  const chosen = scope === undefined ? {} : chosenFrom([RULE_FILTER], queryOf(hash));
  const rule = chosen[RULE_FILTER.param] ?? null;
  const shown = filterRows([RULE_FILTER], scoped, chosen);
  const act = groupByRule(shown.filter((item) => item.severity === 'act'));
  const watch = groupByRule(shown.filter((item) => item.severity === 'watch'));
  const acts = act.reduce((total, group) => total + group.items.length, 0);
  const scopeKey =
    scope === undefined ? '' : [...scope.owners, '', ...scope.repos, '', rule ?? ''].join(' ');
  return (
    <Section title="Attention" count={shown.length}>
      {scope !== undefined && (
        <ScopeBar items={items} inScope={scoped} shown={shown} scope={scope} rule={rule} />
      )}
      {shown.length === 0 && (
        <p className="empty">
          {emptyText(
            items.length === 0
              ? 'Nothing needs you right now.'
              : rule === null
                ? 'Nothing in this scope needs you right now.'
                : `No item matches these filters: they hide ${items.length === 1 ? 'the 1 item there is' : `all ${plural(items.length, 'item')}`}.`,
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
            {SEVERITIES.act.title} <span className="count">{acts}</span>
          </h3>
          <ul className="groups" aria-label={SEVERITIES.act.title}>
            {act.map((group) => (
              <ActGroup
                key={`${group.rule} ${scopeKey}`}
                rule={group.rule}
                items={group.items}
                inWorkstream={inWorkstream}
              />
            ))}
          </ul>
        </div>
      )}
      {watch.length > 0 && (
        <div className="attention attention--watch">
          <h3>
            <Mark shape={SEVERITIES.watch.shape} />
            {SEVERITIES.watch.title} <span className="count">{shown.length - acts}</span>
          </h3>
          <ul className="groups" aria-label={SEVERITIES.watch.title}>
            {watch.map((group) => (
              <Group
                // By the scope and the rule too: under another it is another list, so its
                // groups start by their size again and none is left open with what was not
                // asked for.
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
