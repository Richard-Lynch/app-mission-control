// The one fold (W10): a button that shows or hides part of what is on the page, and nothing else.
// Its state is in the address (route.ts), so a reload, a link and the 30 s refresh all keep it.
// Three things are built on it: a group of rows behind its count (the attention list's groups of
// what is only worth a look), a group that shows its first rows and folds the rest (the pull
// requests' groups, the groups of what needs the reader), and a source's errors in the banner.
import type { ReactNode } from 'react';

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
 * no button.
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
  return (
    <>
      {children(shown, fold.panel)}
      {some && (folds || !fold.open) && (
        <FoldButton fold={fold} rest always>
          <RestWords
            open={fold.open}
            hidden={items.length - FOLD_FIRST}
            first={FOLD_FIRST}
            of={title}
          />
        </FoldButton>
      )}
    </>
  );
}
