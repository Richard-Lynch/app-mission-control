// The state of a fold (Fold.tsx), kept in the address (route.ts): what a press reads and writes.
import { useId, useState } from 'react';

import { foldHref, foldIn, go, shownHref, shownIn, useHash } from './route.ts';

export interface FoldState {
  open: boolean;
  /** Whether the address itself says open or shut: the reader pressed it, or a link did. */
  named: boolean;
  toggle: () => void;
  /** The id for what the fold shows or hides, for `aria-controls`. */
  panel: string;
}

/**
 * The fold of a group of rows, by its `id` in the address. Until the reader presses it, it is as
 * it started when the group first appeared (`startsOpen`, which the caller works out from the
 * group's size then): a poll that makes the group longer or shorter never folds or opens it
 * under the reader. A press is written to the address, and from then on the address decides.
 */
export function useFold(id: string, startsOpen: boolean): FoldState {
  const hash = useHash();
  const [started] = useState(startsOpen);
  const panel = useId();
  const said = foldIn(hash, id);
  const open = said ?? started;
  return {
    open,
    named: said !== null,
    panel,
    toggle: () => {
      // The address as it is at the press, not at the last render: two presses in one turn
      // of the page (a script's, or a test's) must not undo one another.
      go(foldHref(window.location.hash, id, !open));
    },
  };
}

/** The fold of something that is no group of rows and always starts shut: open while the address names it. */
export function useShown(id: string): FoldState {
  const hash = useHash();
  const panel = useId();
  const open = shownIn(hash, id);
  return {
    open,
    named: open,
    panel,
    toggle: () => {
      go(shownHref(window.location.hash, id, !open));
    },
  };
}
