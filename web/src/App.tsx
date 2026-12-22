// Seeded by template-core: this file is yours.
//
// Mission control is one web module, `workstreams` (design section 6), and that module is the whole
// app: it brings its own header, navigation and main landmark, so the shell here adds nothing
// around it. The glob names that module alone: the template's `hello` example is still in
// `src/modules/` until the stream that removes the examples runs `make web-example-off`, and it is
// not part of this app's screen.
import type { WebModule } from './common/module.ts';
import { sortModules } from './common/module.ts';

const found = sortModules(
  import.meta.glob<{ default: WebModule }>('./modules/workstreams/module.tsx', { eager: true }),
);

export function App({ modules = found }: { modules?: WebModule[] }) {
  return (
    <>
      {modules.map(({ title, Component }) => (
        <Component key={title} />
      ))}
    </>
  );
}
