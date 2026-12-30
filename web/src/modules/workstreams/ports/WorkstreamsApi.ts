// What the workstreams module's UI needs from the app (a port): the http adapter implements it, the
// tests' fake too. One method per read endpoint (design section 5); there are no writes in v1.
import type {
  Freshness,
  Milestones,
  Overview,
  Pulls,
  Sessions,
  System,
  Workstream,
} from '../domain/schemas.ts';

/**
 * A2 answered 404 with its `freshness`: what was asked for is not a workstream in the latest
 * GitHub snapshot. The freshness is what tells "it is not one" from "the GitHub data is missing,
 * stale or partial". A 404 that carries none is the adapter's plain `HttpError`.
 */
export class NotAWorkstreamError extends Error {
  override name = 'NotAWorkstreamError';
  readonly status = 404;
  readonly url: string;
  readonly freshness: Freshness;

  constructor(url: string, freshness: Freshness) {
    super(`${url}: HTTP 404, not a workstream`);
    this.url = url;
    this.freshness = freshness;
  }
}

export interface WorkstreamsApi {
  /** A1: counts, the attention list, a card per workstream, and what is in none. */
  overview(): Promise<Overview>;
  /**
   * A2: one workstream by its id (its epic's ref, `owner/repo#number`). Rejects with a
   * `NotAWorkstreamError` when the API says it is not one.
   */
  workstream(id: string): Promise<Workstream>;
  /** A3: every session, as a forest by lineage. */
  sessions(): Promise<Sessions>;
  /** A4: every milestone, by repo then number. */
  milestones(): Promise<Milestones>;
  /** A5: every pull request in the snapshot, by repo then number. */
  pulls(): Promise<Pulls>;
  /** A6: this Mac's resources, and each live session's share of them. */
  system(): Promise<System>;
}
