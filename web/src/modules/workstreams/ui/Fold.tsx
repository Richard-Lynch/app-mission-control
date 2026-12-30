// The one fold (W11): a button that shows or hides part of what is on the page, and nothing else.
// Its state is in the address (route.ts), so a reload, a link and the 30 s refresh all keep it.
// Three things are built on it: a group of rows behind its count (every group of the attention
// list), a group that shows its first rows and folds the rest (the pull requests' groups), and a
// source's errors in the banner.
import type { ReactNode } from 'react';
import { useLayoutEffect, useRef } from 'react';

import { FOLD_FIRST, startsFolded } from '../domain/filters.ts';
import type { FoldState } from './folds.ts';
import { useFold } from './folds.ts';

/**
 * The button of a fold. `rest` is the look of one that stands under the rows it adds to; without
 * it the button is the line that names the group. `always` says what it controls is on the page
 * folded or not (a list that only gets longer).
 */
export function FoldButton({
  fold,
  rest = false,
  always = false,
  children,
}: {
  fold: FoldState;
  rest?: boolean;
  always?: boolean;
  children: ReactNode;
}) {
  return (
    <button
      type="button"
      className={rest ? 'fold fold--rest' : 'fold'}
      aria-expanded={fold.open}
      aria-controls={always || fold.open ? fold.panel : undefined}
      onClick={fold.toggle}
    >
      {children}
    </button>
  );
}

/** The words of a button that shows the rest of a list or puts it away: how many, and of what. */
export function RestWords({
  open,
  hidden,
  first,
  of,
}: {
  open: boolean;
  hidden: number;
  first: number;
  of: string;
}) {
  return (
    <>
      {/* The space is outside the hidden words: a name is put together from trimmed pieces. */}
      {open ? `Show the first ${String(first)} only ` : `Show ${String(hidden)} more `}
      <span className="unseen">in {of}</span>
    </>
  );
}

/**
 * A group's rows, folded to the first `FOLD_FIRST` when the group is long (`startsFolded`), with
 * one button under them that says how many more there are and shows them. `children` renders the
 * rows it is given, in an element with the id it is given. A group with nothing to put away has
 * no button; one the address names keeps its button, so a press never takes away the very
 * control that was pressed.
 *
 * Shown in full, a long group has the button above its rows too: the one under them can be a
 * hundred screens down, and opening the group puts focus on that upper button, so the keyboard
 * goes on into the rows. Folding the group back from either keeps focus on its button, with the
 * button on the screen, and when the group then starts above the screen brings its heading to
 * the top of it first, so the reader is not left looking at another group.
 */
export function FoldedRows<T>({
  id,
  title,
  items,
  always = false,
  children,
}: {
  /** The group's name in the address. */
  id: string;
  /** The group's name in words: the button says what it shows more of. */
  title: string;
  items: readonly T[];
  /** Folded whatever its length: what is merged or closed. */
  always?: boolean;
  children: (shown: readonly T[], panel: string) => ReactNode;
}) {
  const folds = startsFolded(items.length, always);
  const fold = useFold(id, !folds);
  const some = items.length > FOLD_FIRST;
  const shown = fold.open || !some ? items : items.slice(0, FOLD_FIRST);
  const group = useRef<HTMLDivElement>(null);
  const under = useRef<HTMLSpanElement>(null);
  /** Set by a press on one of the group's buttons: what the effect below then tidies up after. */
  const pressing = useRef<'open' | 'shut' | null>(null);
  // In the same step as the render, not after it: an effect of the first render still waiting
  // when the button was pressed would run after the press, and forget it.
  useLayoutEffect(() => {
    if (fold.open && pressing.current === 'open') {
      // The press was on the button under the first rows, which is now under all of them. Focus
      // goes to the same button above the rows, without moving the page (the new rows grow
      // downwards from where the reader is): the next Tab walks into the rows from the top.
      group.current?.querySelector('button')?.focus({ preventScroll: true });
    }
    if (!fold.open && pressing.current === 'shut') {
      // Only when the group now starts above the screen: its heading goes to the top of it.
      // Pressed from the button above the rows, with the heading in view, that moves nothing.
      const whole = group.current?.closest('section') ?? group.current;
      if (whole && whole.getBoundingClientRect().top < 0) {
        whole.scrollIntoView({ block: 'start' });
      }
      // Focus is on the one button left, and that button is on the screen: where three rows
      // are taller than a phone's screen, the page moves just far enough to show it (its
      // margin in styles.css keeps it clear of the phone's navigation).
      under.current?.querySelector('button')?.focus({ preventScroll: true });
      if (under.current && typeof Reflect.get(under.current, 'scrollIntoView') === 'function') {
        under.current.scrollIntoView({ block: 'nearest' });
      }
    }
    pressing.current = null;
  }, [fold.open]);
  const button = some && (folds || !fold.open || fold.named);
  const pressed: FoldState = {
    ...fold,
    toggle: () => {
      pressing.current = fold.open ? 'shut' : 'open';
      fold.toggle();
    },
  };
  const words = (
    <RestWords open={fold.open} hidden={items.length - FOLD_FIRST} first={FOLD_FIRST} of={title} />
  );
  return (
    <div ref={group} className="folded">
      {button && fold.open && (
        <FoldButton fold={pressed} rest always>
          {words}
        </FoldButton>
      )}
      {children(shown, fold.panel)}
      {button && (
        <span ref={under} className="folded-under">
          <FoldButton fold={pressed} rest always>
            {words}
          </FoldButton>
        </span>
      )}
    </div>
  );
}
