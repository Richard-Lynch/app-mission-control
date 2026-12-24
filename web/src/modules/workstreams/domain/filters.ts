// The lists' filters (domain, framework-free): what each view offers to narrow its rows by, how a
// value from the address is read, and which rows pass (design W12). One description per filter,
// read by the one control and the one address mechanism every view shares (ui/Filters.tsx,
// ui/route.ts): a view adds a filter by adding a description here.
import { RULE_TITLES, plural } from './rules.ts';
import type { AttentionItem, Milestone, Pull } from './schemas.ts';
import { AttentionRule, ChecksState } from './schemas.ts';

/** Something a filter can be set to: its value in the address, and its words in the control. */
export interface Option {
  value: string;
  word: string;
}

/** One filter over rows of `T`. */
export interface Filter<T> {
  /** Its name in the address: `#/pulls?checks=failing`. */
  param: string;
  /** Its name beside the control. */
  label: string;
  /** What the control reads when the filter is off. */
  any: string;
  /** What to offer: a fixed list, or what the rows themselves have. */
  options: (rows: readonly T[]) => Option[];
  /** Whether a value from the address is one this filter can be set to at all. */
  accepts: (value: string) => boolean;
  matches: (row: T, value: string) => boolean;
}

/** The filters in force: each filter's value by its name in the address. */
export type Chosen = Readonly<Record<string, string>>;

/** The free text filter's name in the address, and the most of it that is read. */
export const TEXT_PARAM = 'q';
export const TEXT_MAX = 200;

/** A filter with a fixed list of values. A value that is not in the list is not accepted. */
function fixed<T>(
  param: string,
  label: string,
  any: string,
  options: readonly Option[],
  of: (row: T) => string,
): Filter<T> {
  return {
    param,
    label,
    any,
    options: () => [...options],
    accepts: (value) => options.some((option) => option.value === value),
    matches: (row, value) => of(row) === value,
  };
}

/**
 * A filter over what the rows themselves have (a repo, an author), by name. A value shaped like
 * one is accepted even when no row has it: the filter is then in force and matches nothing, which
 * the view says, instead of quietly showing everything.
 */
function seen<T>(
  param: string,
  label: string,
  any: string,
  shape: RegExp,
  of: (row: T) => string | null,
): Filter<T> {
  return {
    param,
    label,
    any,
    options: (rows) =>
      [...new Set(rows.flatMap((row) => of(row) ?? []))]
        .sort()
        .map((value) => ({ value, word: value })),
    accepts: (value) => shape.test(value),
    matches: (row, value) => of(row) === value,
  };
}

const REPO = /^[A-Za-z0-9_.-]+\/[A-Za-z0-9_.-]+$/;
/** An author as GitHub names one: a login, or an app's (`renovate[bot]`). */
const AUTHOR = /^[A-Za-z0-9_.[\]-]{1,100}$/;

function repoOfRef(ref: string): string {
  return ref.slice(0, ref.indexOf('#'));
}

/** The four states a pull request is filtered by: a draft is open, and listed apart from it. */
export function pullState(pull: Pick<Pull, 'state' | 'draft'>): string {
  return pull.state === 'open' && pull.draft ? 'draft' : pull.state;
}

const CHECK_WORDS: Record<ChecksState, string> = {
  passing: 'Passing',
  failing: 'Failing',
  pending: 'Running',
  none: 'No checks',
};

/** V5's filters. Each combines with the others and with the free text. */
export const PULL_FILTERS: readonly Filter<Pull>[] = [
  seen('repo', 'Repo', 'Any repo', REPO, (pull) => repoOfRef(pull.ref)),
  fixed(
    'state',
    'State',
    'Any state',
    [
      { value: 'open', word: 'Open, not a draft' },
      { value: 'draft', word: 'Draft' },
      { value: 'merged', word: 'Merged' },
      { value: 'closed', word: 'Closed, not merged' },
    ],
    pullState,
  ),
  seen('author', 'Author', 'Any author', AUTHOR, (pull) => pull.author),
  fixed(
    'checks',
    'Checks',
    'Any checks',
    ChecksState.options.map((value) => ({ value, word: CHECK_WORDS[value] })),
    (pull) => pull.checks.state,
  ),
  fixed(
    'review',
    'Review',
    'Any review',
    [
      { value: 'approved', word: 'Approved' },
      { value: 'changes_requested', word: 'Changes requested' },
      { value: 'review_required', word: 'Review required' },
      { value: 'none', word: 'No review decision' },
    ],
    (pull) => pull.review_decision ?? 'none',
  ),
];

/** What the free text is looked for in, for a pull request: its ref and its title. */
export function pullText(pull: Pick<Pull, 'ref' | 'title'>): string {
  return `${pull.ref} ${pull.title}`;
}

/** V4's filters. */
export const MILESTONE_FILTERS: readonly Filter<Milestone>[] = [
  seen('repo', 'Repo', 'Any repo', REPO, (milestone) => milestone.repo),
  fixed(
    'state',
    'State',
    'Open or closed',
    [
      { value: 'open', word: 'Open' },
      { value: 'closed', word: 'Closed' },
    ],
    (milestone) => milestone.state,
  ),
];

/**
 * The attention list's filter by rule. It offers the rules the items have, in the design's order
 * (R1 to R8); any of the eight is accepted from the address. Its filter by repo is the scope (W2).
 */
export const RULE_FILTER: Filter<Pick<AttentionItem, 'rule'>> = {
  param: 'rule',
  label: 'Rule',
  any: 'Any rule',
  options: (rows) =>
    AttentionRule.options
      .filter((rule) => rows.some((row) => row.rule === rule))
      .map((rule) => ({ value: rule, word: RULE_TITLES[rule] })),
  accepts: (value) => AttentionRule.options.some((rule) => rule === value),
  matches: (row, value) => row.rule === value,
};

/**
 * The filters the address puts in force: for each filter, the first value under its name, when
 * the filter accepts it. Anything else in the address (a name no filter has, a value that is not
 * one, a second value) is ignored, without an error.
 */
export function chosenFrom<T>(filters: readonly Filter<T>[], params: URLSearchParams): Chosen {
  return Object.fromEntries(
    filters.flatMap(({ param, accepts }) => {
      const value = params.get(param);
      return value !== null && accepts(value) ? [[param, value]] : [];
    }),
  );
}

/**
 * The free text the address holds: as typed, up to `TEXT_MAX` characters. Spaces alone are no
 * text: no row is narrowed by them, so the search box does not show them as a search.
 */
export function textFrom(params: URLSearchParams): string {
  const text = (params.get(TEXT_PARAM) ?? '').slice(0, TEXT_MAX);
  return text.trim() === '' ? '' : text;
}

/** The words of a free text: what is between its spaces, in lower case. */
function wordsOf(text: string): string[] {
  return text.toLowerCase().split(/\s+/).filter(Boolean);
}

export function isFiltered(chosen: Chosen, text = ''): boolean {
  return Object.keys(chosen).length > 0 || wordsOf(text).length > 0;
}

/**
 * The rows that pass every filter in force and hold every word of the free text, in the order
 * they came. The text is matched whatever its case, each word anywhere in `textOf` the row.
 */
export function filterRows<T>(
  filters: readonly Filter<T>[],
  rows: readonly T[],
  chosen: Chosen,
  text = '',
  textOf: (row: T) => string = () => '',
): T[] {
  const inForce = filters.flatMap((filter) => {
    const value = chosen[filter.param];
    return value === undefined ? [] : [{ filter, value }];
  });
  const words = wordsOf(text);
  return rows.filter((row) => {
    const held = words.length === 0 ? '' : textOf(row).toLowerCase();
    return (
      inForce.every(({ filter, value }) => filter.matches(row, value)) &&
      words.every((word) => held.includes(word))
    );
  });
}

/**
 * How a group of rows is shown (W11). A group of more than `FOLD_OVER` rows starts folded, to its
 * first `FOLD_FIRST`; one that `always` folds (what is merged or closed) starts so whatever its
 * length. Nothing folds when there is nothing to put away: a group no longer than `FOLD_FIRST`.
 */
export const FOLD_OVER = 5;
export const FOLD_FIRST = 3;
/**
 * The one group a filter to its rule leaves starts open up to this many rows: they are what was
 * asked for. Longer, it starts folded behind its count like any other, one press away: 900 rows
 * would put everything under the list eighty thousand pixels down a phone.
 */
export const ASKED_OPEN_UP_TO = 50;

export function startsFolded(length: number, always = false): boolean {
  return always ? length > FOLD_FIRST : length > FOLD_OVER;
}

/** What an empty filtered list says, in the sessions view's words: that, and what is hidden. */
export function noMatch(total: number, noun: string): string {
  return `No ${noun} matches these filters: they hide ${total === 1 ? `the 1 ${noun} there is` : `all ${plural(total, noun)}`}.`;
}
