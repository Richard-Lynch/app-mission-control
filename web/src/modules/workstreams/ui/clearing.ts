// A link that takes the filters off leaves the page as it is followed, so focus would fall to
// the top of the document. The link says here that it was pressed, and the filters (Filters.tsx)
// take focus when the address next changes. Said by the press itself, never inferred from where
// focus is: the same change of address by the browser's back button moves nothing.
import type { MouseEvent } from 'react';

let pressed = false;

/** For a clearing link's `onClick`: a plain press, which the page itself follows. */
export function noteCleared(event: MouseEvent): void {
  pressed = event.button === 0 && !event.metaKey && !event.ctrlKey && !event.shiftKey;
}

/** Whether a clearing link was pressed since the last call. It counts for one change of address. */
export function takeCleared(): boolean {
  const was = pressed;
  pressed = false;
  return was;
}
