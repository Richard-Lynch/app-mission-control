// A fake WorkstreamsApi for the tests (never the app): it answers with the committed, invented
// examples (contract/examples/), each parsed by its schema, unless a test gives it another answer.
import milestones from '../../../../../contract/examples/read-milestones.json';
import overview from '../../../../../contract/examples/read-overview.json';
import pulls from '../../../../../contract/examples/read-pulls.json';
import sessions from '../../../../../contract/examples/read-sessions.json';
import system from '../../../../../contract/examples/read-system.json';
import workstream from '../../../../../contract/examples/read-workstream.json';
import { refPath } from '../domain/rules.ts';
import { Milestones, Overview, Pulls, Sessions, System, Workstream } from '../domain/schemas.ts';
import type { WorkstreamsApi } from '../ports/WorkstreamsApi.ts';
import { NotAWorkstreamError } from '../ports/WorkstreamsApi.ts';

/** The six example responses, parsed: what the API answers for the example snapshots. */
export const examples = {
  overview: Overview.parse(overview),
  workstream: Workstream.parse(workstream),
  sessions: Sessions.parse(sessions),
  milestones: Milestones.parse(milestones),
  pulls: Pulls.parse(pulls),
  system: System.parse(system),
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
    system: () => Promise.resolve(examples.system),
    ...overrides,
  };
}

/**
 * What names an example item: the first of these that it has. `ref` (an issue, a PR, an attention
 * row, a tree node), `session_id` (a session), `id` (a workstream card), `repo` and `number`
 * together (a milestone, named as its URL ends: `acme/rocket/milestone/1`), `repo` (an unattached
 * row), `name`, `target` (a source's error). The python tests' `item_ref` reads an item alike.
 */
export function itemRef(item: object): string | null {
  const text = (key: string): string | null => {
    const value: unknown = Reflect.get(item, key);
    return typeof value === 'string' ? value : null;
  };
  const repo = text('repo');
  const number: unknown = Reflect.get(item, 'number');
  const milestone =
    repo !== null && typeof number === 'number' ? `${repo}/milestone/${String(number)}` : repo;
  return (
    text('ref') ?? text('session_id') ?? text('id') ?? milestone ?? text('name') ?? text('target')
  );
}

/**
 * The item of `list` that `ref` names (`itemRef`): how a test picks one item of an example's
 * list, parsed or as the JSON has it, never by its place, so that adding an item to an example
 * moves no test off its own. Exactly one item must answer: it throws on none or on several. A child is found in
 * its parent's list: `exampleItem(exampleItem(teams, lead).children, child)`.
 */
export function exampleItem<T extends object>(list: readonly T[], ref: string): T {
  const found = list.filter((item) => itemRef(item) === ref);
  const [only] = found;
  if (only === undefined || found.length !== 1) {
    const held = list.map((item) => itemRef(item) ?? '(unnamed)').join(', ');
    throw new Error(`${String(found.length)} items named ${ref} among: ${held}`);
  }
  return only;
}

/**
 * The item at `index` of a list the test itself made or the page rendered (never an example's:
 * that is `exampleItem`): it throws instead of handing back undefined.
 */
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
  return {
    overview: fail,
    workstream: fail,
    sessions: fail,
    milestones: fail,
    pulls: fail,
    system: fail,
  };
}
