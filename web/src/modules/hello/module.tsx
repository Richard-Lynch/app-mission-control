// The hello module (App.tsx finds it): the page, given the port over the app's REST routes.
// A hello-world module: replace its echo page with your own.
import { createHttpClient } from '../../common/http.ts';
import type { WebModule } from '../../common/module.ts';
import { httpHelloApi } from './adapters/httpHelloApi.ts';
import { HelloPage } from './ui/HelloPage.tsx';

const api = httpHelloApi(createHttpClient());

const module: WebModule = {
  title: 'Hello',
  Component: () => <HelloPage api={api} />,
};
export default module;
