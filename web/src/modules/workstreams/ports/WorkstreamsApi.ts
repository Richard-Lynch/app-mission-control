// What the workstreams module's UI needs from the app (a port): the http adapter implements it, the
// tests' fake too. One method per read endpoint (design section 5); the web stream adds the rest.
import type { Overview } from '../domain/schemas.ts';

export interface WorkstreamsApi {
  /** A1: counts, the attention list, a card per workstream, and what is in none. */
  overview(): Promise<Overview>;
}
