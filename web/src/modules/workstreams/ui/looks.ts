// How each state reads on screen: its words, its tone and its shape, in one place so that a state
// looks and is named the same in every view.
import { formatMemory, formatPercent, plural } from '../domain/rules.ts';
import type { ChecksState, Pull, Session, SessionState, SystemUsage } from '../domain/schemas.ts';
import type { Shape, Tone } from './parts.tsx';

export interface Look {
  word: string;
  tone: Tone;
  shape: Shape;
}

export const CHECKS: Record<ChecksState, Look> = {
  passing: { word: 'Checks passing', tone: 'ok', shape: 'check' },
  failing: { word: 'Checks failing', tone: 'act', shape: 'cross' },
  pending: { word: 'Checks running', tone: 'watch', shape: 'half' },
  none: { word: 'No checks', tone: 'quiet', shape: 'dash' },
};

/** A PR's checks in words, naming the failing ones: `Checks failing: lint, test`. */
export function checksText(checks: Pull['checks']): string {
  return [CHECKS[checks.state].word, checks.failing.join(', ')]
    .filter((part) => part !== '')
    .join(': ');
}

export const SESSION_STATES: Record<SessionState, Look> = {
  busy: { word: 'Busy', tone: 'ok', shape: 'dot' },
  idle: { word: 'Idle', tone: 'quiet', shape: 'ring' },
  stopped: { word: 'Stopped', tone: 'quiet', shape: 'square' },
  failed: { word: 'Failed', tone: 'act', shape: 'cross' },
  dead: { word: 'Dead', tone: 'act', shape: 'cross' },
};

/** A session's name, or a short form of its id when it has none. */
export function sessionName(session: Pick<Session, 'name' | 'session_id'>): string {
  return session.name ?? `Unnamed ${session.session_id.slice(0, 8)}`;
}

/** `CPU 12.5%, memory 1.9 GB, 9 processes`: the CPU is a share of the whole Mac. */
export function usageText(usage: SystemUsage): string {
  return `CPU ${formatPercent(usage.cpu_percent)}, memory ${formatMemory(usage.memory_bytes)}, ${plural(usage.processes, 'process', 'processes')}`;
}
