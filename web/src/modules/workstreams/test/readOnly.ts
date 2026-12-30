// For the tests (never the app): the proof that v1 is read-only (design section 1, W3). A test
// presses a view's buttons, chooses its filters' options, types in its search boxes and, after
// each of those, clicks every link then on the page (in-app and out), and asks what was called:
// of the port, the reads and nothing else; of the browser's ways to send something (fetch,
// XMLHttpRequest, sendBeacon, a form), none at all. A view reaches the API through the port
// alone, so a control that posts when it is clicked, chosen or typed in shows up as one or the
// other.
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
  'system',
];

export interface Pressed {
  buttons: number;
  filters: number;
  links: number;
}

/** With at most this many selects on the page, every combination of their options is chosen. */
export const ALL_COMBINATIONS_UP_TO = 2;

/** What is typed into each search box, in turn: a letter, words no row holds, and nothing. */
export const TYPED: readonly string[] = ['a', 'no such row anywhere', ''];

export interface ReadOnlyWatch<Api> {
  /** The port to give the view: the one given, with every call to it noted by name. */
  api: Api;
  /**
   * One rule: after each interaction, every link on the page. An interaction is a click on a
   * button, a choice of one option of a `select` or a text typed into a search box (an `input`);
   * before the first one, and after each, the
   * view is let follow the address (a `hashchange`, which jsdom does not deliver by itself in
   * time) and every link (`a[href]`, in-app or out) not yet clicked is clicked, each link
   * element once. A link's click handlers run but the link is not followed (nothing navigates
   * and no window opens), so the view under test stays, and the address is put back.
   *
   * The interactions: every button on the page, and every one an interaction brings onto it, is
   * clicked, and clicked a second time if it is still on the page once each has been clicked
   * once (so a fold is seen open and shut, whichever way it started); then the options of every
   * `select` are chosen, the choices left to change the address as they do in the app: every
   * combination of them when the page has at most `ALL_COMBINATIONS_UP_TO` selects, and with
   * more (five filters of five options are thousands of combinations) every option of each
   * select by itself and with every option of each select after it, the others as they were;
   * then each of `TYPED` is typed into every `input`, the last of them leaving it empty: once
   * with the selects as the choosing left them, and again under every option of each select by
   * itself, the other selects as they were. After each choice and each text the buttons then
   * on the page are pressed as above. At the end the
   * address is put back to where it started. How many of each that was (filters: selects and
   * inputs; links: elements clicked).
   *
   * What it knowingly does not do or reach:
   * - what following a link would show (another view, a chosen scope, the page for an address
   *   that is no view): it never follows one, so a test opens each such address itself;
   * - what only other data or time brings onto the page (an error, an empty or not refreshed
   *   list, a later poll): a test renders that state and calls this there;
   * - combinations of the buttons: it clicks one at a time, so not every set of folds is open at
   *   once, and a button that leaves the page after its first click is clicked once only;
   * - with more than `ALL_COMBINATIONS_UP_TO` selects, three or more selects set at once;
   * - a text with two or more selects set at once (with at most `ALL_COMBINATIONS_UP_TO`
   *   selects: with any combination but the last one chosen and those one select away from
   *   it), a text that is none of `TYPED`, and two search boxes filled at once;
   * - any event but a click on a button or a link and a change of a `select` or an `input`: a
   *   handler for a key, a pointer, a focus or a hover is not run;
   * - any other control (a `textarea`, a form, an editable element, an `input` that is no text
   *   box): the tests that use this assert the page has none.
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
      const start = window.location.hash;
      /** Let the view see the address as it is now. */
      const follow = async () => {
        await act(async () => {
          window.dispatchEvent(new HashChangeEvent('hashchange'));
          await Promise.resolve();
        });
      };
      // Most of what can be pressed is a link. A link may not send anything either: each is
      // clicked, so a handler on it runs, without being followed.
      const clicked = new Set<Element>();
      const stay = (event: Event) => {
        event.preventDefault();
      };
      const clickLinks = async () => {
        const address = window.location.hash;
        document.addEventListener('click', stay);
        for (const link of document.querySelectorAll('a[href]')) {
          if (!clicked.has(link)) {
            clicked.add(link);
            fireEvent.click(link);
            await settle();
          }
        }
        document.removeEventListener('click', stay);
        window.location.hash = address;
      };
      /** The rule: after each interaction, every link on the page. */
      const after = async () => {
        await settle();
        await follow();
        await clickLinks();
      };
      const presses = new Map<Element, number>();
      const press = async (button: Element) => {
        presses.set(button, (presses.get(button) ?? 0) + 1);
        fireEvent.click(button);
        await after();
      };
      /** Every button is pressed, then again for as long as one on the page has been pressed once. */
      const pressButtons = async () => {
        const due = () =>
          [...document.querySelectorAll('button, [role="button"]')].find(
            (button) => !presses.has(button),
          ) ??
          [...presses.keys()].find((button) => button.isConnected && presses.get(button) === 1);
        for (let next = due(); next !== undefined; next = due()) {
          await press(next);
        }
      };
      let selects = 0;
      /** Every option of the `select` at `index`, and under each, those of the ones after it. */
      const choose = async (index: number) => {
        const at = () => [...document.querySelectorAll('select')].at(index);
        selects = Math.max(selects, document.querySelectorAll('select').length);
        for (const value of [...(at()?.options ?? [])].map((option) => option.value)) {
          const select = at();
          if (select !== undefined) {
            fireEvent.change(select, { target: { value } });
            await after();
            await pressButtons();
            await choose(index + 1);
          }
        }
      };

      /** The `select` at `index` set to `value`, as the reader would. */
      const set = async (index: number, value: string) => {
        const select = [...document.querySelectorAll('select')].at(index);
        if (select !== undefined) {
          fireEvent.change(select, { target: { value } });
          await after();
          await pressButtons();
        }
      };
      const optionsAt = (index: number) =>
        [...([...document.querySelectorAll('select')].at(index)?.options ?? [])].map(
          (option) => option.value,
        );
      /** Every option of each `select` by itself, and with every option of each one after it. */
      const choosePairs = async () => {
        const found = [...document.querySelectorAll('select')].map((select) => select.value);
        selects = Math.max(selects, found.length);
        for (const [index, first] of found.entries()) {
          for (const value of optionsAt(index)) {
            await set(index, value);
            for (let other = index + 1; other < found.length; other += 1) {
              for (const second of optionsAt(other)) {
                await set(other, second);
              }
              await set(other, found[other] ?? '');
            }
          }
          await set(index, first);
        }
      };
      let inputs = 0;
      const boxes = () => [...document.querySelectorAll('input')];
      /** Each of `TYPED` into every box, with the selects as they are. */
      const typeEach = async () => {
        for (let index = 0; index < inputs; index += 1) {
          for (const value of TYPED) {
            const box = boxes().at(index);
            if (box !== undefined) {
              fireEvent.change(box, { target: { value } });
              await after();
              await pressButtons();
            }
          }
        }
      };
      /** The texts with the selects as they are, then under every option of each select. */
      const type = async () => {
        inputs = boxes().length;
        if (inputs === 0) {
          return;
        }
        await typeEach();
        const found = [...document.querySelectorAll('select')].map((select) => select.value);
        for (const [index, first] of found.entries()) {
          for (const value of optionsAt(index)) {
            await set(index, value);
            await typeEach();
          }
          await set(index, first);
        }
      };

      await after();
      await pressButtons();
      if (document.querySelectorAll('select').length > ALL_COMBINATIONS_UP_TO) {
        await choosePairs();
      } else {
        await choose(0);
      }
      await type();
      window.location.hash = start;
      await follow();
      return { buttons: presses.size, filters: selects + inputs, links: clicked.size };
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
