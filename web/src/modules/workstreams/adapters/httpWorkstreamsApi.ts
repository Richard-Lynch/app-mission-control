// The workstreams port over the app's REST routes (/api/workstreams/...), through common/http.ts: its
// errors are common/errors.ts's.
import type { HttpClient } from '../../../common/http.ts';
import { Overview } from '../domain/schemas.ts';
import type { WorkstreamsApi } from '../ports/WorkstreamsApi.ts';

export function httpWorkstreamsApi(http: HttpClient): WorkstreamsApi {
  return {
    overview: () => http.get('/api/workstreams/overview', Overview),
  };
}
