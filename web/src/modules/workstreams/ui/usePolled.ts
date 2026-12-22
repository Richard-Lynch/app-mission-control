// Polling (design D11): ask now, then every interval while the tab is visible. A hidden tab asks
// nothing; when it is shown again it asks at once, so what is read is never a stale page that
// looks live. A failed poll keeps the last answer and says so: the view decides how to show both.
import { useEffect, useState } from 'react';

export const POLL_MS = 30_000;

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
    let request = 0;
    let timer: ReturnType<typeof setInterval> | undefined;

    const ask = () => {
      request += 1;
      const mine = request;
      load().then(
        (data) => {
          // Only the latest request's answer counts, and none after the view has gone.
          if (mine === request) {
            setPolled({ data, loadedAt: Date.now(), failure: null });
          }
        },
        (error: unknown) => {
          if (mine === request) {
            setPolled((last) => ({ ...last, failure: { error } }));
          }
        },
      );
    };
    const sync = () => {
      clearInterval(timer);
      if (document.visibilityState === 'visible') {
        ask();
        timer = setInterval(ask, intervalMs);
      }
    };

    sync();
    document.addEventListener('visibilitychange', sync);
    return () => {
      request = Number.NaN; // equal to nothing: a late answer is dropped
      clearInterval(timer);
      document.removeEventListener('visibilitychange', sync);
    };
  }, [load, intervalMs]);

  return polled;
}

/** This device's clock (ms), ticking every second: what ages on screen are counted with. */
export function useNow(): number {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const timer = setInterval(() => {
      setNow(Date.now());
    }, 1000);
    return () => {
      clearInterval(timer);
    };
  }, []);
  return now;
}
