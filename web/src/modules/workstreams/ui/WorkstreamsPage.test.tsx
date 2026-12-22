import { render, screen } from '@testing-library/react';
import { expect, test } from 'vitest';

import { HttpError } from '../../../common/errors.ts';
import { fakeWorkstreamsApi } from '../test/fakeWorkstreamsApi.ts';
import { WorkstreamsPage } from './WorkstreamsPage.tsx';

test('shows the overview counts', async () => {
  render(<WorkstreamsPage api={fakeWorkstreamsApi()} />);
  expect(screen.getByText('Loading…')).toBeInTheDocument();
  expect(await screen.findByRole('status')).toHaveTextContent('1 workstreams, 3 need action');
});

test('shows a failure in words', async () => {
  render(
    <WorkstreamsPage api={fakeWorkstreamsApi(new HttpError('/api/workstreams/overview', 503))} />,
  );
  expect(await screen.findByRole('alert')).toHaveTextContent('HTTP 503');
});
