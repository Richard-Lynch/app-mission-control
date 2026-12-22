// The workstreams port over the app's REST routes (/api/workstreams/...), through common/http.ts: its
// errors are common/errors.ts's. Every call is a GET: the app is read-only (design section 1).
import type { HttpClient } from '../../../common/http.ts';
import { refPath } from '../domain/rules.ts';
import { Milestones, Overview, Pulls, Sessions, Workstream } from '../domain/schemas.ts';
import type { WorkstreamsApi } from '../ports/WorkstreamsApi.ts';

const BASE = '/api/workstreams';

export function httpWorkstreamsApi(http: HttpClient): WorkstreamsApi {
  return {
    overview: () => http.get(`${BASE}/overview`, Overview),
    workstream: (id) => http.get(`${BASE}/items/${refPath(id)}`, Workstream),
    sessions: () => http.get(`${BASE}/sessions`, Sessions),
    milestones: () => http.get(`${BASE}/milestones`, Milestones),
    pulls: () => http.get(`${BASE}/pulls`, Pulls),
  };
}
