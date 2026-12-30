// V6 the system: this Mac's CPU, memory, swap, load and disk, and which live session uses what
// (design D21). One measurement, as old as the banner's System cell says; nothing here is history.
import { useCallback } from 'react';

import {
  formatDisk,
  formatMemory,
  formatPercent,
  plural,
  secondsSince,
  formatDuration,
} from '../domain/rules.ts';
import type { SystemMachine, SystemSessionRow, SystemView as Measured } from '../domain/schemas.ts';
import type { WorkstreamsApi } from '../ports/WorkstreamsApi.ts';
import { Empty, Frame } from './Frame.tsx';
import { sessionName, usageText } from './looks.ts';
import { Section } from './parts.tsx';
import { workstreamHref } from './route.ts';
import { usePolled } from './usePolled.ts';

/** One of the Mac's own numbers: how much of it is used, as a bar and in words. */
function Gauge({
  name,
  used,
  total,
  children,
}: {
  name: string;
  used: number;
  total: number;
  children: string;
}) {
  return (
    <li className="row">
      <p className="row-main">{name}</p>
      <div className="progress">
        <progress value={used} max={Math.max(total, 1)} aria-label={`${name}: ${children}`} />
      </div>
      <p className="row-meta">{children}</p>
    </li>
  );
}

function Machine({ machine }: { machine: SystemMachine }) {
  const diskUsed = machine.disk_total_bytes - machine.disk_free_bytes;
  const load = [machine.load_1m, machine.load_5m, machine.load_15m].map((n) => n.toFixed(2));
  return (
    <ul className="rows" aria-label="This Mac">
      <Gauge name="CPU" used={machine.cpu_percent} total={100}>
        {`${formatPercent(machine.cpu_percent)} of ${plural(machine.cpu_count, 'core')} busy. Load ${load.join(', ')} (1, 5, 15 min)`}
      </Gauge>
      <Gauge name="Memory" used={machine.memory_used_bytes} total={machine.memory_total_bytes}>
        {`${formatMemory(machine.memory_used_bytes)} of ${formatMemory(machine.memory_total_bytes)} used, ${formatMemory(machine.memory_compressed_bytes)} of it compressed`}
      </Gauge>
      <Gauge name="Swap" used={machine.swap_used_bytes} total={machine.swap_total_bytes}>
        {`${formatMemory(machine.swap_used_bytes)} of ${formatMemory(machine.swap_total_bytes)} used`}
      </Gauge>
      <Gauge name="Disk" used={diskUsed} total={machine.disk_total_bytes}>
        {`${formatDisk(machine.disk_free_bytes)} free of ${formatDisk(machine.disk_total_bytes)}`}
      </Gauge>
    </ul>
  );
}

/** Whose the use is. Memory is each process's footprint, so the two do not add up to "used". */
function Split({ system }: { system: Measured }) {
  const rows = [
    { name: 'Live sessions', usage: system.attributed },
    { name: 'Everything else', usage: system.other },
  ];
  return (
    <Section title="Where it goes">
      <table>
        <thead>
          <tr>
            <th scope="col">Used by</th>
            <th scope="col">CPU</th>
            <th scope="col">Memory</th>
            <th scope="col">Processes</th>
          </tr>
        </thead>
        <tbody>
          {rows.map(({ name, usage }) => (
            <tr key={name}>
              <th scope="row">{name}</th>
              <td>{formatPercent(usage.cpu_percent)}</td>
              <td>{formatMemory(usage.memory_bytes)}</td>
              <td>{usage.processes}</td>
            </tr>
          ))}
        </tbody>
      </table>
      <p className="quiet">
        {system.untraced_cpu_percent > 0 &&
          `Another ${formatPercent(system.untraced_cpu_percent)} of the CPU could not be traced to a process, such as one that ended while the Mac was measured. `}
        CPU is a share of the whole Mac. Memory counts what each process has compressed or swapped
        out too, so it can come to more than the Mac has.
      </p>
    </Section>
  );
}

function SessionUse({ row }: { row: SystemSessionRow }) {
  return (
    <li className="row">
      <p className="row-main">{sessionName(row)}</p>
      <p className="row-meta">{usageText(row)}</p>
      <p className="row-meta">
        {row.account === null ? 'Not in the sessions snapshot' : `Account ${row.account}`}
        {row.workstream !== null && (
          <>
            , in <a href={workstreamHref(row.workstream)}>{row.workstream}</a>
          </>
        )}
      </p>
    </li>
  );
}

/** V6. */
export function SystemView({ api }: { api: WorkstreamsApi }) {
  const polled = usePolled(useCallback(() => api.system(), [api]));
  return (
    <>
      <h1>System</h1>
      <Frame polled={polled} what="the system">
        {({ freshness, system }, time) =>
          system === null || freshness.system === null ? (
            <p className="empty">
              This Mac has not been measured: the system source is optional and has never reported.
              The README has the steps, under “This Mac’s resources”.
            </p>
          ) : (
            <>
              <p className="tally">
                Measured {formatDuration(secondsSince(freshness.system.collected_at, time))} ago
              </p>
              <Section title="This Mac">
                <Machine machine={system.machine} />
              </Section>
              <Split system={system} />
              <Section title="Live sessions" count={system.sessions.length}>
                {system.sessions.length === 0 ? (
                  <Empty
                    nothing="No live session was running."
                    freshness={freshness}
                    sources={['system']}
                  />
                ) : (
                  <ul className="rows" aria-label="Live sessions by memory">
                    {system.sessions.map((row) => (
                      <SessionUse key={row.session_id} row={row} />
                    ))}
                  </ul>
                )}
              </Section>
            </>
          )
        }
      </Frame>
    </>
  );
}
