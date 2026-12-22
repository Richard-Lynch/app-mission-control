// What the hello module's UI needs from the app (a port): the http adapter implements it, the
// tests' fake too.
import type { Echo } from '../domain/schemas.ts';

export interface HelloApi {
  /** The text back, stamped with when the app received it. */
  echo(text: string): Promise<Echo>;
}
