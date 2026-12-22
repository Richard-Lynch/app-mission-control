// The workstreams module (App.tsx finds it): the page, given the port over the app's REST routes.
// Workstreams, sessions, milestones and pull requests joined from the latest snapshots.
import { createHttpClient } from '../../common/http.ts';
import type { WebModule } from '../../common/module.ts';
import { httpWorkstreamsApi } from './adapters/httpWorkstreamsApi.ts';
import { WorkstreamsPage } from './ui/WorkstreamsPage.tsx';

const api = httpWorkstreamsApi(createHttpClient());

const module: WebModule = {
  title: 'Workstreams',
  Component: () => <WorkstreamsPage api={api} />,
};
export default module;
