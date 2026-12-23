// Whether the answer a view is showing still counts as refreshed (domain/rules.ts, `isRefreshed`).
// Frame knows it and provides it, so that whatever stands in for an empty list inside a view can
// tell "there is nothing" from "there was nothing when this page last heard".
import { createContext } from 'react';

/** True outside a Frame: a list shown with no request behind it has nothing to be late with. */
export const Refreshed = createContext(true);
