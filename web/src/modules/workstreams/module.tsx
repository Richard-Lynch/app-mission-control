// The workstreams module (App.tsx finds it): the app's shell and views, given the port over the
// app's REST routes. Workstreams, sessions, milestones and pull requests joined from the latest
// snapshots.
import { createHttpClient } from '../../common/http.ts';
import type { WebModule } from '../../common/module.ts';
import { httpWorkstreamsApi } from './adapters/httpWorkstreamsApi.ts';
import { Shell } from './ui/Shell.tsx';

const api = httpWorkstreamsApi(createHttpClient());

const module: WebModule = {
  title: 'Workstreams',
  Component: () => <Shell api={api} />,
};
export default module;
