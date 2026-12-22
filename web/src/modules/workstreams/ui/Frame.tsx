// What every view stands in: the state of its request (loading, failed, loaded, loaded but failing
// to refresh) and the freshness banner, which is on every loaded view and never hidden (U6).
import type { ReactNode } from 'react';

import { HttpError, describe } from '../../../common/errors.ts';
import type { Health } from '../domain/rules.ts';
import {
  SOURCE_NAMES,
  answeredAt,
  emptyText,
  formatDuration,
  healthOf,
  plural,
} from '../domain/rules.ts';
import type { Freshness, SourceFreshness, SourceName } from '../domain/schemas.ts';
import { SOURCES } from '../domain/schemas.ts';
import type { Shape } from './parts.tsx';
import { Mark } from './parts.tsx';
import type { Polled } from './usePolled.ts';
import { POLL_MS, useNow } from './usePolled.ts';

const HEALTH: Record<Health, { word: string; shape: Shape }> = {
  current: { word: 'Current', shape: 'check' },
  partial: { word: 'Partial', shape: 'half' },
  stale: { word: 'Stale', shape: 'alert' },
  never: { word: 'Never reported', shape: 'ring' },
};

function SourceCell({
  name,
  source,
  elapsed,
}: {
  name: SourceName;
  source: SourceFreshness | null;
  elapsed: number;
}) {
  const health = healthOf(source);
  const { word, shape } = HEALTH[health];
  return (
    <li className={`source source--${health}`}>
      <p className="source-head">
        <Mark shape={shape} />
        <span className="source-name">{SOURCE_NAMES[name]}</span>
        <strong className="source-state">{word}</strong>
      </p>
      {source === null ? (
        <p className="source-age">No snapshot yet. Run the collector.</p>
      ) : (
        <>
          <p className="source-age">
            Collected {formatDuration(source.age_s + elapsed)} ago
            {health === 'stale' && !source.complete && ', and partial'}
          </p>
          {source.errors.length > 0 && (
            <ul className="source-errors" aria-label={`${SOURCE_NAMES[name]} could not read`}>
              {source.errors.map((error) => (
                <li key={`${error.target} ${error.message}`}>
                  {error.target}: {error.message}
                </li>
              ))}
            </ul>
          )}
        </>
      )}
    </li>
  );
}

/** Each source's state and the age of its data, counted up from when the answer arrived. */
export function FreshnessBanner({ freshness, elapsed }: { freshness: Freshness; elapsed: number }) {
  return (
    <section className="freshness" aria-label="Data freshness">
      <ul>
        {SOURCES.map((name) => (
          <SourceCell key={name} name={name} source={freshness[name]} elapsed={elapsed} />
        ))}
      </ul>
    </section>
  );
}

/**
 * In place of an empty list built from `sources`. It says `nothing` outright only when they are
 * all current: an empty list from a stale, partial or silent source is not the truth (D3).
 */
export function Empty({
  nothing,
  freshness,
  sources,
}: {
  nothing: string;
  freshness: Freshness;
  sources: readonly SourceName[];
}) {
  return <p className="empty">{emptyText(nothing, freshness, sources)}</p>;
}

function explain(error: unknown, notFound: string): string {
  if (error instanceof HttpError && error.status === 404) {
    return notFound;
  }
  if (error instanceof HttpError && error.status === 503) {
    return 'The app cannot read a stored snapshot (HTTP 503), so it shows nothing rather than something wrong. Run the collector again.';
  }
  return describe(error);
}

const RETRY = `Trying again every ${String(POLL_MS / 1000)} s while this tab is open.`;

export function Frame<T extends { freshness: Freshness }>({
  polled,
  what,
  notFound = 'Nothing is at this address (HTTP 404).',
  children,
}: {
  polled: Polled<T>;
  /** What is being loaded, as in "Loading the overview". */
  what: string;
  /** What a 404 means here. */
  notFound?: string;
  /** The view, given the answer and the app's clock now (ms). */
  children: (data: T, time: number) => ReactNode;
}) {
  const now = useNow();
  const { data, loadedAt, failure } = polled;

  if (data === null) {
    if (failure === null) {
      return (
        <div className="loading" role="status">
          <p>Loading {what}…</p>
          <div className="skeleton" aria-hidden="true">
            <span />
            <span />
            <span />
          </div>
        </div>
      );
    }
    return (
      <div className="failed" role="alert">
        <h2>
          <Mark shape="cross" />
          Could not load {what}
        </h2>
        <p>{explain(failure.error, notFound)}</p>
        <p className="quiet">{RETRY}</p>
      </div>
    );
  }

  const elapsed = Math.max(0, Math.floor((now - loadedAt) / 1000));
  const time = (answeredAt(data.freshness) ?? loadedAt) + elapsed * 1000;
  return (
    <>
      {failure !== null && (
        <div className="failed failed--refresh" role="alert">
          <p>
            <Mark shape="cross" />
            <strong>Not refreshing.</strong> {explain(failure.error, notFound)}
          </p>
          <p className="quiet">
            Below is what was loaded {formatDuration(elapsed)} ago. {RETRY}
          </p>
        </div>
      )}
      <FreshnessBanner freshness={data.freshness} elapsed={elapsed} />
      <p className="checked">
        Checked {formatDuration(elapsed)} ago, every {plural(POLL_MS / 1000, 'second')}
      </p>
      {children(data, time)}
    </>
  );
}
