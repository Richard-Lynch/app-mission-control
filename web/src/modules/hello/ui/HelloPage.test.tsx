import { render, screen } from '@testing-library/react';
import { userEvent } from '@testing-library/user-event';
import { expect, test } from 'vitest';

import { HttpError } from '../../../common/errors.ts';
import type { HelloApi } from '../ports/HelloApi.ts';
import { fakeHelloApi } from '../test/fakeHelloApi.ts';
import { HelloPage } from './HelloPage.tsx';

async function sendAda(api: HelloApi) {
  render(<HelloPage api={api} />);
  const input = screen.getByLabelText('Text');
  await userEvent.clear(input);
  await userEvent.type(input, 'Ada');
  await userEvent.click(screen.getByRole('button', { name: 'Echo' }));
}

test('shows the echo', async () => {
  const api = fakeHelloApi();
  await sendAda(api);
  expect(await screen.findByRole('status')).toHaveTextContent('Ada');
  expect(api.calls).toEqual(['Ada']);
});

test('shows a failure in words', async () => {
  await sendAda(fakeHelloApi(new HttpError('/api/hello/echo', 503)));
  expect(await screen.findByRole('alert')).toHaveTextContent('HTTP 503');
});
