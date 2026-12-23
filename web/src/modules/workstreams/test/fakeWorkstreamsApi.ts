// A fake WorkstreamsApi for the tests (never the app): it answers with the committed, invented
// examples (contract/examples/), each parsed by its schema, unless a test gives it another answer.
import milestones from '../../../../../contract/examples/read-milestones.json';
import overview from '../../../../../contract/examples/read-overview.json';
import pulls from '../../../../../contract/examples/read-pulls.json';
import sessions from '../../../../../contract/examples/read-sessions.json';
import workstream from '../../../../../contract/examples/read-workstream.json';
import { refPath } from '../domain/rules.ts';
import { Milestones, Overview, Pulls, Sessions, Workstream } from '../domain/schemas.ts';
import type { WorkstreamsApi } from '../ports/WorkstreamsApi.ts';
import { NotAWorkstreamError } from '../ports/WorkstreamsApi.ts';

/** The five example responses, parsed: what the API answers for the example snapshots. */
export const examples = {
  overview: Overview.parse(overview),
  workstream: Workstream.parse(workstream),
  sessions: Sessions.parse(sessions),
  milestones: Milestones.parse(milestones),
  pulls: Pulls.parse(pulls),
};

/** Serves the examples; `overrides` replaces the methods a test wants to answer differently. */
export function fakeWorkstreamsApi(overrides: Partial<WorkstreamsApi> = {}): WorkstreamsApi {
  return {
    overview: () => Promise.resolve(examples.overview),
    // As the API: 404, with the freshness, for anything that is not a workstream.
    workstream: (id) =>
      id === examples.workstream.workstream.id
        ? Promise.resolve(examples.workstream)
        : Promise.reject(
            new NotAWorkstreamError(
              `/api/workstreams/items/${refPath(id)}`,
              examples.overview.freshness,
            ),
          ),
    sessions: () => Promise.resolve(examples.sessions),
    milestones: () => Promise.resolve(examples.milestones),
    pulls: () => Promise.resolve(examples.pulls),
    ...overrides,
  };
}

/** The item at `index`, for a test that knows it is there: it throws instead of handing back undefined. */
export function nth<T>(list: readonly T[], index: number): T {
  const item = list[index];
  if (item === undefined) {
    throw new Error(`no item ${String(index)} in a list of ${String(list.length)}`);
  }
  return item;
}

/** A fake whose every call fails with `error`. */
export function failingWorkstreamsApi(error: Error): WorkstreamsApi {
  const fail = () => Promise.reject(error);
  return { overview: fail, workstream: fail, sessions: fail, milestones: fail, pulls: fail };
}
