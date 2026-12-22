// Seeded by template-core: this file is yours.
import { render, screen } from '@testing-library/react';
import { expect, test, vi } from 'vitest';

import { App } from './App.tsx';
import { sortModules } from './common/module.ts';

test('the app is the workstreams module: its header, navigation and main', () => {
  // The module's own http adapter: the request stays open, so this is the loading state.
  vi.stubGlobal(
    'fetch',
    vi.fn<typeof fetch>(() => new Promise(() => null)),
  );
  render(<App />);
  expect(screen.getByRole('banner')).toHaveTextContent('Mission control');
  expect(screen.getByRole('navigation', { name: 'Views' })).toBeInTheDocument();
  expect(screen.getByRole('main')).toHaveTextContent('Loading the overview…');
  expect(fetch).toHaveBeenCalledExactlyOnceWith('/api/workstreams/overview', {
    headers: { accept: 'application/json' },
  });
});

test('a module is rendered as it is, with nothing around it', () => {
  const { container } = render(
    <App modules={[{ title: 'Notes', Component: () => <p>no notes yet</p> }]} />,
  );
  expect(container.innerHTML).toBe('<p>no notes yet</p>');
});

test('modules are ordered by title', () => {
  const module = (title: string) => ({ default: { title, Component: () => null } });
  const titles = sortModules({ b: module('Beta'), a: module('Alpha') }).map(({ title }) => title);
  expect(titles).toEqual(['Alpha', 'Beta']);
});
