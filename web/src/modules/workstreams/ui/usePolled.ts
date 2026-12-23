// Polling (design D11): ask now, then every interval while the tab is visible. A hidden tab asks
// nothing; when it is shown again it asks at once, so what is read is never a stale page that
// looks live. A failed poll keeps the last answer and says so: the view decides how to show both.
//
// One request at a time: a tick that comes while a request is still out is skipped, never a
// second request that supersedes the first. Superseding would mean that against an API slower
// than the interval no request is ever listened to, and nothing ever fails either. The port's
// adapter bounds every request below the interval (adapters/timeoutFetch.ts), so a request has
// settled, one way or the other, before the next tick.
//
// The one ask that is not dropped is the one made when the tab is shown again: if a request is
// still out then (one sent just before the tab was hidden), that ask is owed, and is sent as soon
// as the request settles. Otherwise the reader would look at an answer from before the tab was
// hidden for up to a whole interval.
import { useEffect, useState } from 'react';

import { POLL_MS } from '../domain/rules.ts';

export { POLL_MS };

/** How often the ages on screen are counted again. */
export const TICK_MS = 5000;

export interface Polled<T> {
  /** The last good answer; null until there is one. */
  data: T | null;
  /** This device's clock (ms) when `data` arrived. */
  loadedAt: number;
  /** The latest request's failure; null when it succeeded or none has finished. */
  failure: { error: unknown } | null;
}

export function usePolled<T>(load: () => Promise<T>, intervalMs: number = POLL_MS): Polled<T> {
  const [polled, setPolled] = useState<Polled<T>>({ data: null, loadedAt: 0, failure: null });

  useEffect(() => {
    let gone = false;
    let out = false;
    // An ask was skipped when the tab was shown again: it is sent when the request out settles.
    let owed = false;
    let timer: ReturnType<typeof setInterval> | undefined;

    const settle = (next: (last: Polled<T>) => Polled<T>) => {
      out = false;
      // Nothing is shown, or asked, after the view has gone.
      if (gone) {
        return;
      }
      setPolled(next);
      if (owed) {
        sync();
      }
    };
    /** Whether the request was sent: not while another is still out. */
    const ask = (): boolean => {
      if (out) {
        return false;
      }
      out = true;
      load().then(
        (data) => {
          const loadedAt = Date.now();
          settle(() => ({ data, loadedAt, failure: null }));
        },
        (error: unknown) => {
          settle((last) => ({ ...last, failure: { error } }));
        },
      );
      return true;
    };
    // A function declaration, so `settle` above can call it.
    function sync() {
      clearInterval(timer);
      // A tab hidden again before the request settled is owed nothing: it asks when next shown.
      owed = false;
      if (document.visibilityState === 'visible') {
        owed = !ask();
        timer = setInterval(ask, intervalMs);
      }
    }

    sync();
    document.addEventListener('visibilitychange', sync);
    return () => {
      gone = true;
      clearInterval(timer);
      document.removeEventListener('visibilitychange', sync);
    };
  }, [load, intervalMs]);

  return polled;
}

/**
 * This device's clock (ms), read again every `TICK_MS`: what ages on screen are counted with. Not
 * every second: nothing here is read to the second, and each tick renders the whole view. It is
 * also read at once when the tab is shown again: a browser slows or stops a hidden tab's timers,
 * and the ages must not stand at what they were when the tab was left.
 */
export function useNow(): number {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const read = () => {
      setNow(Date.now());
    };
    const shown = () => {
      if (document.visibilityState === 'visible') {
        read();
      }
    };
    const timer = setInterval(read, TICK_MS);
    document.addEventListener('visibilitychange', shown);
    return () => {
      clearInterval(timer);
      document.removeEventListener('visibilitychange', shown);
    };
  }, []);
  return now;
}
