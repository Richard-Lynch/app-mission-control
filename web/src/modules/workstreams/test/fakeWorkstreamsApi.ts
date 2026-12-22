// A fake WorkstreamsApi for the tests (never the app): it answers with the committed example
// (contract/examples/), or fails with the error it is given.
import example from '../../../../../contract/examples/read-overview.json';
import { Overview } from '../domain/schemas.ts';
import type { WorkstreamsApi } from '../ports/WorkstreamsApi.ts';

export function fakeWorkstreamsApi(failure?: Error): WorkstreamsApi {
  return {
    overview: () => (failure ? Promise.reject(failure) : Promise.resolve(Overview.parse(example))),
  };
}
