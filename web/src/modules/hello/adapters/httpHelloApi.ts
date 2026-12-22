// The hello port over the app's REST routes (/api/hello/...), through common/http.ts: its
// errors are common/errors.ts's.
import type { HttpClient } from '../../../common/http.ts';
import { Echo } from '../domain/schemas.ts';
import type { HelloApi } from '../ports/HelloApi.ts';

export function httpHelloApi(http: HttpClient): HelloApi {
  return {
    echo: (text) => http.get('/api/hello/echo', Echo, { text }),
  };
}
