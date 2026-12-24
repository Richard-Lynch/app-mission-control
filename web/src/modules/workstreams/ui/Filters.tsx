// The one set of filter controls (W11): a select per filter and, where a view has one, a search
// box, each writing the address and nothing else (route.ts). The rows that pass are worked out in
// the domain (filters.ts); this is only what the reader chooses with, how many rows it leaves, and
// the way back.
import type { ReactNode } from 'react';

import type { Chosen, Filter, Option } from '../domain/filters.ts';
import { TEXT_MAX, TEXT_PARAM } from '../domain/filters.ts';
import { plural } from '../domain/rules.ts';
import { bareHref, filterHref, go, useHash } from './route.ts';

/** One filter's control. An empty value is the filter off. */
export function Choose({
  label,
  any,
  value,
  options,
  missing,
  onChoose,
}: {
  label: string;
  any: string;
  value: string | null;
  options: readonly Option[];
  /** What to say of a value in force that is not among `options`: "no session has it". */
  missing: string;
  onChoose: (value: string | null) => void;
}) {
  return (
    <label>
      {label}
      <select
        value={value ?? ''}
        onChange={(event) => {
          onChoose(event.target.value || null);
        }}
      >
        <option value="">{any}</option>
        {options.map((option) => (
          <option key={option.value} value={option.value}>
            {option.word}
          </option>
        ))}
        {/* A value from the address that nothing has: the filter is applied, so the control
            says so instead of reading as if it were off. */}
        {value !== null && !options.some((option) => option.value === value) && (
          <option value={value}>
            {value} ({missing})
          </option>
        )}
      </select>
    </label>
  );
}

/**
 * A view's filters, set from the address and writing it. `search` is the label of the free text
 * box, for a view that has one. A box, never a form: there is nothing to submit.
 */
export function Filters<T>({
  filters,
  rows,
  chosen,
  noun,
  search,
  text = '',
}: {
  filters: readonly Filter<T>[];
  /** Every row, before any filter: what a filter by name offers. */
  rows: readonly T[];
  chosen: Chosen;
  /** One row, in words: "pull request". */
  noun: string;
  search?: string;
  text?: string;
}) {
  return (
    <div className="filters" role="group" aria-label="Filters">
      {filters.map((filter) => (
        <Choose
          key={filter.param}
          label={filter.label}
          any={filter.any}
          value={chosen[filter.param] ?? null}
          options={filter.options(rows)}
          missing={`no ${noun} has it`}
          onChoose={(value) => {
            go(filterHref(window.location.hash, filter.param, value));
          }}
        />
      ))}
      {search !== undefined && (
        <label className="search">
          {search}
          <input
            type="search"
            value={text}
            maxLength={TEXT_MAX}
            autoComplete="off"
            spellCheck={false}
            onChange={(event) => {
              go(filterHref(window.location.hash, TEXT_PARAM, event.target.value), true);
            }}
          />
        </label>
      )}
    </div>
  );
}

/** How many rows the filters leave, of how many, and the one control that takes them all off. */
export function Matched({
  shown,
  total,
  noun,
  filtered,
  children,
}: {
  shown: number;
  total: number;
  noun: string;
  filtered: boolean;
  children?: ReactNode;
}) {
  const hash = useHash();
  return (
    <p className="tally" role="status">
      Showing {shown} of {plural(total, noun)}
      {filtered && (
        <>
          : the filters hide {total - shown}. <a href={bareHref(hash)}>Clear the filters</a>
        </>
      )}
      {children}
    </p>
  );
}
