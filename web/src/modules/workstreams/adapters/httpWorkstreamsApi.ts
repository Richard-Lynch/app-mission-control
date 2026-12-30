// The workstreams port over the app's REST routes (/api/workstreams/...), through common/http.ts: its
// errors are common/errors.ts's. Every call is a GET: the app is read-only (design section 1).
//
// One route is asked through `send` itself: A2, whose 404 has a body the views need (`freshness`,
// which tells "not a workstream" from "GitHub data is missing or partial"). The shared client
// drops the body of every answer that is not a success, so that request is made here, with the
// same headers and the same error classes.
import { HttpError, NetworkError, ResponseShapeError } from '../../../common/errors.ts';
import { createHttpClient } from '../../../common/http.ts';
import { refPath } from '../domain/rules.ts';
import {
  Milestones,
  NotFound,
  Overview,
  Pulls,
  Sessions,
  System,
  Workstream,
} from '../domain/schemas.ts';
import type { WorkstreamsApi } from '../ports/WorkstreamsApi.ts';
import { NotAWorkstreamError } from '../ports/WorkstreamsApi.ts';

const BASE = '/api/workstreams';

async function workstream(send: typeof fetch, id: string): Promise<Workstream> {
  const url = `${BASE}/items/${refPath(id)}`;
  let response: Response;
  try {
    response = await send(url, { headers: { accept: 'application/json' } });
  } catch (error) {
    throw new NetworkError(url, error);
  }
  const body: unknown = await response.json().catch(() => undefined);
  if (response.status === 404) {
    // A 404 from anything else on the way (no `freshness`) stays a plain 404.
    const notFound = NotFound.safeParse(body);
    throw notFound.success
      ? new NotAWorkstreamError(url, notFound.data.freshness)
      : new HttpError(url, 404);
  }
  if (!response.ok) {
    throw new HttpError(url, response.status);
  }
  const parsed = Workstream.safeParse(body);
  if (!parsed.success) {
    throw new ResponseShapeError(url, parsed.error.message);
  }
  return parsed.data;
}

/** The port over `send` (a fetch): the shared client for five routes, `send` itself for A2. */
export function httpWorkstreamsApi(send: typeof fetch): WorkstreamsApi {
  const http = createHttpClient(send);
  return {
    overview: () => http.get(`${BASE}/overview`, Overview),
    workstream: (id) => workstream(send, id),
    sessions: () => http.get(`${BASE}/sessions`, Sessions),
    milestones: () => http.get(`${BASE}/milestones`, Milestones),
    pulls: () => http.get(`${BASE}/pulls`, Pulls),
    system: () => http.get(`${BASE}/system`, System),
  };
}
