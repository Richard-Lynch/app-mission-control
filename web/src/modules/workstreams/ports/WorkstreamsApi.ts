// What the workstreams module's UI needs from the app (a port): the http adapter implements it, the
// tests' fake too. One method per read endpoint (design section 5); there are no writes in v1.
import type { Milestones, Overview, Pulls, Sessions, Workstream } from '../domain/schemas.ts';

export interface WorkstreamsApi {
  /** A1: counts, the attention list, a card per workstream, and what is in none. */
  overview(): Promise<Overview>;
  /** A2: one workstream by its id (its epic's ref, `owner/repo#number`). */
  workstream(id: string): Promise<Workstream>;
  /** A3: every session, as a forest by lineage. */
  sessions(): Promise<Sessions>;
  /** A4: every milestone, by repo then number. */
  milestones(): Promise<Milestones>;
  /** A5: every pull request in the snapshot, by repo then number. */
  pulls(): Promise<Pulls>;
}
