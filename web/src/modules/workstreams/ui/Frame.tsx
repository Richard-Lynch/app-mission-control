// What every view stands in: the state of its request (loading, failed, loaded, loaded but failing
// to refresh) and the freshness banner, which is on every loaded view and never hidden (U6).
import type { ReactNode } from 'react';
import { useContext } from 'react';

import { HttpError, describe } from '../../../common/errors.ts';
import type { ShownHealth } from '../domain/rules.ts';
import {
  SOURCE_NAMES,
  answeredAt,
  emptyText,
  formatDuration,
  isExpected,
  isRefreshed,
  plural,
  shownHealth,
  sourceRefreshed,
} from '../domain/rules.ts';
import type { Freshness, SourceFreshness, SourceName } from '../domain/schemas.ts';
import { SOURCES } from '../domain/schemas.ts';
import { NotAWorkstreamError } from '../ports/WorkstreamsApi.ts';
import { FoldButton, RestWords } from './Fold.tsx';
import { useShown } from './folds.ts';
import type { Shape } from './parts.tsx';
import { Mark } from './parts.tsx';
import { Refreshed } from './refreshed.ts';
import type { Polled } from './usePolled.ts';
import { POLL_MS, useNow } from './usePolled.ts';

const HEALTH: Record<ShownHealth, { word: string; shape: Shape }> = {
  current: { word: 'Current', shape: 'check' },
  partial: { word: 'Partial', shape: 'half' },
  stale: { word: 'Stale', shape: 'alert' },
  never: { word: 'Never reported', shape: 'ring' },
  // What the last answer said is no longer known to hold: never "Current" on old data.
  unrefreshed: { word: 'Not refreshed', shape: 'cross' },
};

/**
 * How many of a source's errors the banner lists before it folds the rest (W11): a collection that
 * could not read eighty repos must not stand eighty lines above every view.
 */
export const ERRORS_FIRST = 5;

/** What a source could not read: the first `ERRORS_FIRST`, and the rest behind one button that counts them. */
function SourceErrors({ name, errors }: { name: SourceName; errors: SourceFreshness['errors'] }) {
  const fold = useShown(`${name}-errors`);
  const title = `${SOURCE_NAMES[name]} could not read`;
  const shown = fold.open ? errors : errors.slice(0, ERRORS_FIRST);
  return (
    <>
      <ul id={fold.panel} className="source-errors" aria-label={title}>
        {shown.map((error) => (
          <li key={`${error.target} ${error.message}`}>
            {error.target}: {error.message}
          </li>
        ))}
      </ul>
      {errors.length > ERRORS_FIRST && (
        <FoldButton fold={fold} rest always>
          <RestWords
            open={fold.open}
            hidden={errors.length - ERRORS_FIRST}
            first={ERRORS_FIRST}
            of={`what ${title}`}
          />
        </FoldButton>
      )}
    </>
  );
}

function SourceCell({
  name,
  source,
  elapsed,
  refreshed,
}: {
  name: SourceName;
  source: SourceFreshness | null;
  elapsed: number;
  refreshed: boolean;
}) {
  const health = shownHealth(source, refreshed);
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
            {health !== 'partial' && !source.complete && ', and partial'}
          </p>
          {source.errors.length > 0 && <SourceErrors name={name} errors={source.errors} />}
        </>
      )}
    </li>
  );
}

/**
 * Each source's state and the age of its data, counted up from when the answer arrived. A source
 * is not shown as current or partial once a refresh has `failed`, once the answer is older than
 * two poll intervals (a tab shown again after a long time hidden, while its re-ask is out), or
 * once the snapshot the answer told of has passed the source's own stale limit with no newer
 * answer (`sourceRefreshed`). The system source is left out until it first reports (D21).
 */
export function FreshnessBanner({
  freshness,
  elapsed,
  failed,
}: {
  freshness: Freshness;
  elapsed: number;
  failed: boolean;
}) {
  return (
    <section className="freshness" aria-label="Data freshness">
      <ul>
        {SOURCES.filter((name) => isExpected(name, freshness[name])).map((name) => (
          <SourceCell
            key={name}
            name={name}
            source={freshness[name]}
            elapsed={elapsed}
            refreshed={sourceRefreshed(freshness[name], elapsed, failed)}
          />
        ))}
      </ul>
    </section>
  );
}

/**
 * In place of an empty list built from `sources`. It says `nothing` outright only when they are
 * all current and the view's answer is still refreshed: an empty list from a stale, partial or
 * silent source, or under a "Not refreshed" banner, is not the truth (D3). `children` follow the
 * sentence: a way out of the empty list, such as a link that takes the filters off.
 */
export function Empty({
  nothing,
  freshness,
  sources,
  children,
}: {
  nothing: string;
  freshness: Freshness;
  sources: readonly SourceName[];
  children?: ReactNode;
}) {
  const refreshed = useContext(Refreshed);
  return (
    <p className="empty">
      {emptyText(nothing, freshness, sources, refreshed)}
      {children !== undefined && children !== false && <> {children}</>}
    </p>
  );
}

type NotAWorkstream = (freshness: Freshness) => string;

function explain(error: unknown, notFound: string, notAWorkstream?: NotAWorkstream): string {
  if (error instanceof NotAWorkstreamError && notAWorkstream) {
    return notAWorkstream(error.freshness);
  }
  if (
    error instanceof NotAWorkstreamError ||
    (error instanceof HttpError && error.status === 404)
  ) {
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
  notAWorkstream,
  children,
}: {
  polled: Polled<T>;
  /** What is being loaded, as in "Loading the overview". */
  what: string;
  /** What a 404 means here. */
  notFound?: string;
  /** What a workstream's 404 means, given the freshness it carries (rules.ts, `notAWorkstreamText`). */
  notAWorkstream?: NotAWorkstream;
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
        <p>{explain(failure.error, notFound, notAWorkstream)}</p>
        <p className="quiet">{RETRY}</p>
      </div>
    );
  }

  const elapsed = Math.max(0, Math.floor((now - loadedAt) / 1000));
  const time = (answeredAt(data.freshness) ?? loadedAt) + elapsed * 1000;
  const refreshed = isRefreshed(data.freshness, elapsed, failure !== null);
  return (
    <Refreshed value={refreshed}>
      {failure !== null && (
        <div className="failed failed--refresh">
          {/* The alert is only what does not change: an age that ticks inside a live region would
              be announced again at every tick. */}
          <p role="alert">
            <Mark shape="cross" />
            <strong>Not refreshing.</strong> {explain(failure.error, notFound, notAWorkstream)} What
            is below is the last answer, not the current state.
          </p>
          <p className="quiet">
            It was loaded {formatDuration(elapsed)} ago. {RETRY}
          </p>
        </div>
      )}
      <FreshnessBanner freshness={data.freshness} elapsed={elapsed} failed={failure !== null} />
      <p className="checked">
        Checked {formatDuration(elapsed)} ago, every {plural(POLL_MS / 1000, 'second')}
      </p>
      {children(data, time)}
    </Refreshed>
  );
}
