// The external link check (design D12), in the two places a URL could become a link: the schema
// every answer is parsed with, and `Out`, the one component that renders a link out.
import { render, screen } from '@testing-library/react';
import { describe, expect, test } from 'vitest';

import { GithubUrl } from '../domain/schemas.ts';
import { Out } from './parts.tsx';

/** Hosts that only look like github.com, and URLs that are not https. */
const ELSEWHERE = [
  'https://github.com.evil.example/acme/rocket/issues/1',
  'https://github.com@evil.example/acme/rocket/issues/1',
  'https://github.com:pass@evil.example/acme/rocket',
  'https://github.com.evil.example',
  'https://github.community/acme/rocket',
  'https://evil.example/https://github.com/acme/rocket',
  'https://evil.example/?next=https://github.com/',
  'https://api.github.com/repos/acme/rocket',
  'https://GITHUB.COM.evil.example/',
  'http://github.com/acme/rocket',
  '//github.com/acme/rocket',
  'javascript:alert("https://github.com/")',
  ' https://github.com/acme/rocket',
  'https://github.com',
  '',
];

describe('a URL that is not on github.com', () => {
  test.each(ELSEWHERE)('%j is never a link', (href) => {
    render(<Out href={href}>Fuel line checks</Out>);
    expect(screen.queryByRole('link')).toBeNull();
    // What it names is still shown, as plain text.
    expect(screen.getByText('Fuel line checks').tagName).toBe('SPAN');
  });

  test.each(ELSEWHERE)('%j is refused by the schema', (href) => {
    expect(GithubUrl.safeParse(href).success).toBe(false);
  });

  test.each(ELSEWHERE.filter((href) => href.startsWith('https://')))(
    '%j really is another host, or has none of its own path',
    (href) => {
      const url = new URL(href);
      expect(url.origin === 'https://github.com' && href.startsWith(`${url.origin}/`)).toBe(false);
    },
  );
});

describe('a URL on github.com', () => {
  const href = 'https://github.com/acme/rocket/issues/1';

  test('is a link out, and the page it opens is told nothing of this one', () => {
    render(<Out href={href}>Fuel line checks</Out>);
    const link = screen.getByRole('link', { name: 'Fuel line checks' });
    expect(link).toHaveAttribute('href', href);
    expect(link).toHaveAttribute('rel', 'noreferrer');
    expect(new URL(href).host).toBe('github.com');
  });

  test('is accepted by the schema', () => {
    expect(GithubUrl.safeParse(href).success).toBe(true);
  });
});
