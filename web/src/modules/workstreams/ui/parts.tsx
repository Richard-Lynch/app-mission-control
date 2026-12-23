// The small pieces every view is built from. A state is never told by colour alone: each tone
// comes with a shape (Mark) and a word.
import type { ReactNode } from 'react';

import { formatDuration, progressText, secondsSince } from '../domain/rules.ts';

export type Shape = 'check' | 'cross' | 'dot' | 'ring' | 'half' | 'alert' | 'square' | 'dash';

const SHAPES: Record<Shape, ReactNode> = {
  check: <path d="M3 8.5l3.2 3.2L13 4.8" fill="none" stroke="currentColor" strokeWidth="2.2" />,
  cross: <path d="M4 4l8 8M12 4l-8 8" fill="none" stroke="currentColor" strokeWidth="2.2" />,
  dot: <circle cx="8" cy="8" r="5" fill="currentColor" />,
  ring: <circle cx="8" cy="8" r="4.5" fill="none" stroke="currentColor" strokeWidth="2" />,
  half: (
    <>
      <circle cx="8" cy="8" r="4.5" fill="none" stroke="currentColor" strokeWidth="2" />
      <path d="M8 3.5a4.5 4.5 0 0 0 0 9z" fill="currentColor" />
    </>
  ),
  alert: (
    <path d="M8 2l6.5 11.5h-13zM7.2 6.5h1.6v3.6H7.2zM7.2 11h1.6v1.4H7.2z" fill="currentColor" />
  ),
  square: <rect x="3.5" y="3.5" width="9" height="9" fill="currentColor" />,
  dash: <path d="M3.5 8h9" fill="none" stroke="currentColor" strokeWidth="2.2" />,
};

/** A state's shape. Decorative: the word beside it says the same. */
export function Mark({ shape }: { shape: Shape }) {
  return (
    <svg className="mark" viewBox="0 0 16 16" aria-hidden="true" focusable="false">
      {SHAPES[shape]}
    </svg>
  );
}

/** `act` needs the reader, `watch` is worth a look, `ok` is fine, `quiet` is only a fact. */
export type Tone = 'act' | 'watch' | 'ok' | 'quiet';

/** A short labelled fact: a shape when it is a state, and its words. */
export function Tag({
  tone = 'quiet',
  shape,
  children,
}: {
  tone?: Tone;
  shape?: Shape;
  children: ReactNode;
}) {
  return (
    <span className={`tag tag--${tone}`}>
      {shape && <Mark shape={shape} />}
      {children}
    </span>
  );
}

/**
 * A link out to GitHub: every issue, PR and milestone has one. It links nowhere else (design D12):
 * the schemas already refuse another URL, and this is the last place one could become a link, so
 * anything that is not an `https://github.com/` URL is shown as plain text.
 */
export function Out({ href, children }: { href: string; children: ReactNode }) {
  if (!href.startsWith('https://github.com/')) {
    return <span>{children}</span>;
  }
  return (
    <a className="out" href={href} rel="noreferrer">
      {children}
    </a>
  );
}

/** How long ago `at` was, counted on the app's clock (`time`, ms). */
export function Ago({ at, time }: { at: string; time: number }) {
  return (
    <time dateTime={at} title={at}>
      {formatDuration(secondsSince(at, time))} ago
    </time>
  );
}

/**
 * Done out of total, as a bar and in words. `missing` is a workstream's gap (design G10): what
 * GitHub counts and the snapshot does not hold is said beside the count, so 0/0 never stands alone
 * for a tree that is only not collected. The bar is measured against the held and the missing
 * together: a child that is not collected is not known to be done, so the bar is never full while
 * there is a gap.
 */
export function Progress({
  done,
  total,
  noun,
  missing = 0,
}: {
  done: number;
  total: number;
  noun: string;
  missing?: number;
}) {
  return (
    <div className="progress">
      <progress
        value={done}
        max={Math.max(total + missing, 1)}
        aria-label={progressText(done, total, noun, missing)}
      />
      <span aria-hidden="true">
        {(missing === 0 || total > 0) && `${String(done)}/${String(total)}`}
        {missing > 0 && total > 0 && ', '}
        {missing > 0 && `${String(missing)} not collected`}
      </span>
    </div>
  );
}

/** A section of a view under its own heading, with how many it lists when that is known. */
export function Section({
  title,
  count,
  children,
}: {
  title: string;
  count?: number;
  children: ReactNode;
}) {
  return (
    <section className="section" aria-label={title}>
      <h2>
        {title}
        {count !== undefined && <span className="count"> {count}</span>}
      </h2>
      {children}
    </section>
  );
}
