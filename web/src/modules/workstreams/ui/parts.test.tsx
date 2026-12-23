// The external link check (design D12), in the two places a URL could become a link: the schema
// every answer is parsed with, and `Out`, the one component that renders a link out.
// And the progress bar, which is never full while part of the tree is not collected (G10).
import { render, screen } from '@testing-library/react';
import { describe, expect, test } from 'vitest';

import { GithubUrl } from '../domain/schemas.ts';
import { Out, Progress } from './parts.tsx';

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

describe('a progress bar', () => {
  function bar(name: string) {
    return screen.getByRole<HTMLProgressElement>('progressbar', { name });
  }

  test('is not full while children are missing: two closed and one not collected', () => {
    render(<Progress done={2} total={2} noun="issue" missing={1} />);
    const shown = bar('2 of 2 issues done, and 1 sub-issue not in the snapshot');
    // Measured against the three GitHub counts, not the two the snapshot holds.
    expect(shown).toHaveAttribute('value', '2');
    expect(shown).toHaveAttribute('max', '3');
    expect(shown.position).toBeCloseTo(2 / 3);
    expect(shown.parentElement).toHaveTextContent('2/2, 1 not collected');
  });

  test('is full when the whole tree is held and done', () => {
    render(<Progress done={2} total={2} noun="issue" />);
    const shown = bar('2 of 2 issues done');
    expect(shown).toHaveAttribute('max', '2');
    expect(shown.position).toBe(1);
  });

  test('is empty, against the gap, when none of the tree is held', () => {
    render(<Progress done={0} total={0} noun="issue" missing={5} />);
    const shown = bar('Progress not known: 5 sub-issues not in the snapshot');
    expect(shown).toHaveAttribute('max', '5');
    expect(shown.position).toBe(0);
  });

  test('is empty when there is nothing to do and nothing missing', () => {
    render(<Progress done={0} total={0} noun="issue" />);
    const shown = bar('0 of 0 issues done');
    expect(shown).toHaveAttribute('max', '1');
    expect(shown.position).toBe(0);
  });
});
