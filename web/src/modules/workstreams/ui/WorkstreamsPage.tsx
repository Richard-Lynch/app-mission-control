// The workstreams module's page: it talks to the app only through its port. A placeholder that
// proves the wiring (port, adapter, schema, example): the web stream replaces it with the views.
import { useEffect, useState } from 'react';

import { describe } from '../../../common/errors.ts';
import type { Counts } from '../domain/schemas.ts';
import type { WorkstreamsApi } from '../ports/WorkstreamsApi.ts';

export function WorkstreamsPage({ api }: { api: WorkstreamsApi }) {
  const [counts, setCounts] = useState<Counts | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    api.overview().then(
      (overview) => {
        setCounts(overview.counts);
      },
      (failure: unknown) => {
        setError(describe(failure));
      },
    );
  }, [api]);

  if (error !== null) {
    return <p role="alert">{error}</p>;
  }
  if (counts === null) {
    return <p>Loading…</p>;
  }
  return (
    <output>
      {counts.workstreams} workstreams, {counts.attention_act} need action
    </output>
  );
}
