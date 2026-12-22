// Seeded by template-core: this file is yours.
import type { WebModule } from './common/module.ts';
import { sortModules } from './common/module.ts';

const found = sortModules(
  import.meta.glob<{ default: WebModule }>('./modules/*/module.tsx', { eager: true }),
);

export function App({ modules = found }: { modules?: WebModule[] }) {
  return (
    <main>
      <h1>app-mission-control</h1>
      {modules.map(({ title, Component }) => (
        <section key={title} aria-label={title}>
          <h2>{title}</h2>
          <Component />
        </section>
      ))}
    </main>
  );
}
