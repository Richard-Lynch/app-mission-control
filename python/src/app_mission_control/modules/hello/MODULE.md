---
# Validated frontmatter (a flat YAML subset). Never edit `depends_on` by hand: `make deps-sync`
# writes it from the code's imports, so a new dependency shows up as a reviewed diff here.
name: hello
summary: "A hello-world module: replace its echo tool with your own."
owner: template
status: example
depends_on: []
interfaces: [rest, mcp, cli]
---

# Hello

A hello-world module: replace its echo tool with your own.

## Shape

- `domain/`: `models.py`, pydantic schemas, the single source of truth for every boundary.
  Framework-free: plain Python and pydantic.
- `ports/`: `inbound.py`, the async use-case port the interfaces call; `outbound.py`, the driven
  ports this module needs from outside (implemented in `adapters/`).
- `application/`: `service.py`, the use cases: implements `ports/inbound.py` over the driven
  ports. Framework-free.
- `adapters/`: one file per interface over the use-case port (never the service), plus the real
  driven adapters.
- `module.py`: wires the service to its adapters; `registry.py` lists it.

## Rules

`make lint` enforces them: domain < ports < application < adapters inside the module; no framework
in `domain` or `application`; other modules only through their `ports` and only as declared in
`depends_on`; `common` freely.
