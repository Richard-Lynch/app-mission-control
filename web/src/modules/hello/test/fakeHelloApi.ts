// A fake HelloApi for the tests (never the app): it echoes, or fails with the error it is given.
import type { HelloApi } from '../ports/HelloApi.ts';

export function fakeHelloApi(failure?: Error): HelloApi & { calls: string[] } {
  const calls: string[] = [];
  return {
    calls,
    echo: (text) => {
      calls.push(text);
      return failure
        ? Promise.reject(failure)
        : Promise.resolve({ text, received_at: '2026-01-01T00:00:00Z' });
    },
  };
}
