// A fetch that gives up. The shared client (common/http.ts, the template's) has no timeout, so a
// server that accepts a request and never answers would leave a view loading, or looking fresh,
// for ever. Here the request is aborted and rejected after `ms`; common/http.ts turns any rejection
// into a NetworkError, so a request that hangs fails exactly like one that cannot connect.
//
// The bound is below the poll interval (30 s): a request has always settled before the next tick.

export const REQUEST_TIMEOUT_MS = 20_000;

export function timeoutFetch(
  send: typeof fetch = (input, init) => fetch(input, init),
  ms: number = REQUEST_TIMEOUT_MS,
): typeof fetch {
  return (input, init) => {
    const controller = new AbortController();
    let timer: ReturnType<typeof setTimeout> | undefined;
    // The rejection does not wait for `send` to honour the signal: it may never do so.
    const late = new Promise<never>((_, reject) => {
      timer = setTimeout(() => {
        const error = new Error(`no answer within ${String(ms)} ms`);
        controller.abort(error);
        reject(error);
      }, ms);
    });
    return Promise.race([send(input, { ...init, signal: controller.signal }), late]).finally(() => {
      clearTimeout(timer);
    });
  };
}
