// For the tests (never the app): the proof that v1 is read-only (design section 1, W3). A test
// presses everything a view offers (buttons, filters and its in-app links, whichever state of the
// buttons brings a link onto the page) and then asks what was called: of the port, the reads and
// nothing else; of the browser's ways to send something (fetch, XMLHttpRequest, sendBeacon, a
// form), none at all. A view reaches the API through the port alone, so a control that posts shows
// up as one or the other.
import { act, fireEvent } from '@testing-library/react';
import { expect, vi } from 'vitest';

import type { WorkstreamsApi } from '../ports/WorkstreamsApi.ts';

/** The port's methods that read. In v1 that is every one of them. */
export const READS: readonly string[] = [
  'overview',
  'workstream',
  'sessions',
  'milestones',
  'pulls',
];

export interface Pressed {
  buttons: number;
  filters: number;
  links: number;
}

export interface ReadOnlyWatch<Api> {
  /** The port to give the view: the one given, with every call to it noted by name. */
  api: Api;
  /**
   * Press every button on the page, and those a press brings onto it, each twice (so a fold is
   * seen both open and shut, whichever way it started), then choose every option of every
   * `select`. The in-app links (`a[href^="#"]`) are clicked before any press and again after
   * every single press, each link element once: a link is clicked in whichever of those states
   * has it on the page, so one inside a fold that starts open is clicked before the press that
   * shuts it. A link's handlers run but the link is not followed, so the view under test stays,
   * and the address is put back after each. How many of each that was (links: elements clicked).
   */
  pressEverything: () => Promise<Pressed>;
  /** Fails unless every call so far was a read of the port, and nothing was sent any other way. */
  expectOnlyReads: () => void;
}

/**
 * Watch `api` and the browser's ways to send something, until the test's mocks are restored. Every
 * method of `api` is watched, whatever it is called: one that is not in `READS` is a write.
 */
export function watchWrites<Api extends WorkstreamsApi>(api: Api): ReadOnlyWatch<Api> {
  const calls: string[] = [];
  const watched = new Proxy(api, {
    get(target, name, receiver): unknown {
      const value: unknown = Reflect.get(target, name, receiver);
      if (typeof value !== 'function') {
        return value;
      }
      return (...args: unknown[]): unknown => {
        calls.push(String(name));
        return Reflect.apply(value, target, args);
      };
    },
  });
  const fetched = vi
    .spyOn(globalThis, 'fetch')
    .mockRejectedValue(new Error('a test sends nothing'));
  const opened = vi.spyOn(XMLHttpRequest.prototype, 'open').mockImplementation(() => undefined);
  // jsdom has no sendBeacon: one is put there so that a call to it is seen, not a TypeError.
  const beacon = vi.fn(() => true);
  Object.defineProperty(navigator, 'sendBeacon', { value: beacon, configurable: true });
  const submitted = vi.fn((event: Event) => {
    event.preventDefault();
  });
  document.addEventListener('submit', submitted);

  const settle = async () => {
    await act(async () => {
      await Promise.resolve();
    });
  };

  return {
    api: watched,
    pressEverything: async () => {
      // Most of what can be pressed is a link. A link may not send anything either: each is
      // clicked, so a handler on it runs, without being followed. Which links are on the page
      // depends on the buttons, so this runs in every state the presses below go through.
      const clicked = new Set<Element>();
      const stay = (event: Event) => {
        event.preventDefault();
      };
      const clickLinks = async () => {
        const address = window.location.hash;
        document.addEventListener('click', stay);
        for (const link of document.querySelectorAll('a[href^="#"]')) {
          if (!clicked.has(link)) {
            clicked.add(link);
            fireEvent.click(link);
            await settle();
          }
        }
        document.removeEventListener('click', stay);
        window.location.hash = address;
      };
      const press = async (button: Element) => {
        fireEvent.click(button);
        await settle();
        await clickLinks();
      };
      await clickLinks();
      const pressed = new Set<Element>();
      const unpressed = () =>
        [...document.querySelectorAll('button, [role="button"]')].find(
          (button) => !pressed.has(button),
        );
      for (let next = unpressed(); next !== undefined; next = unpressed()) {
        pressed.add(next);
        await press(next);
      }
      for (const button of pressed) {
        await press(button);
      }
      const selects = [...document.querySelectorAll('select')];
      for (const select of selects) {
        for (const value of [...select.options].map((option) => option.value)) {
          fireEvent.change(select, { target: { value } });
          await settle();
        }
      }
      return { buttons: pressed.size, filters: selects.length, links: clicked.size };
    },
    expectOnlyReads: () => {
      document.removeEventListener('submit', submitted);
      expect(calls.filter((name) => !READS.includes(name))).toEqual([]);
      expect(fetched).not.toHaveBeenCalled();
      expect(opened).not.toHaveBeenCalled();
      expect(beacon).not.toHaveBeenCalled();
      expect(submitted).not.toHaveBeenCalled();
    },
  };
}
