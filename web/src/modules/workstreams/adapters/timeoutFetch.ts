// A fetch that gives up. The shared client (common/http.ts, the template's) has no timeout, so a
// server that accepts a request and never answers would leave a view loading, or looking fresh,
// for ever. Here the request is aborted and rejected after `ms`, whether it is the headers or the
// end of the body that has not come; common/http.ts turns any rejection into a NetworkError, so a
// request that hangs fails exactly like one that cannot connect.
//
// The bound is below the poll interval (30 s): a request has always settled before the next tick.
//
// A caller's own abort signal (`init.signal`) is honoured as well as the bound: whichever comes
// first aborts the request and rejects it, with that signal's reason.

export const REQUEST_TIMEOUT_MS = 20_000;

/** Why `signal` was aborted, as an Error: a caller may abort with any value, or with none. */
function abortReason(signal: AbortSignal): Error {
  const reason: unknown = signal.reason;
  return reason instanceof Error ? reason : new Error('the request was aborted', { cause: reason });
}

export function timeoutFetch(
  send: typeof fetch = (input, init) => fetch(input, init),
  ms: number = REQUEST_TIMEOUT_MS,
): typeof fetch {
  return (input, init) => {
    const asked = init?.signal;
    if (asked?.aborted === true) {
      // Aborted before it was sent: nothing is sent.
      return Promise.reject(abortReason(asked));
    }
    const controller = new AbortController();
    let timer: ReturnType<typeof setTimeout> | undefined;
    let heard: (() => void) | undefined;
    // The rejection does not wait for `send` to honour the signal: it may never do so.
    const stopped = new Promise<never>((_, reject) => {
      const stop = (error: Error) => {
        controller.abort(error);
        reject(error);
      };
      timer = setTimeout(() => {
        stop(new Error(`no answer within ${String(ms)} ms`));
      }, ms);
      if (asked) {
        heard = () => {
          stop(abortReason(asked));
        };
        asked.addEventListener('abort', heard, { once: true });
      }
    });
    // The bound covers the whole request, not only the wait for its headers: the body is read to
    // its end here, on a copy, before the response is handed on. A body that stalls half way is
    // then a request that did not answer in time, and the caller reads a body that is all there.
    const whole = send(input, { ...init, signal: controller.signal }).then(async (response) => {
      await response.clone().arrayBuffer();
      return response;
    });
    return Promise.race([whole, stopped]).finally(() => {
      clearTimeout(timer);
      if (heard) {
        asked?.removeEventListener('abort', heard);
      }
    });
  };
}
