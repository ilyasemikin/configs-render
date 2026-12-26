# configs-render

Render JSON, TOML and text configuration files from container environment variables.
Designed to run once before application services in Docker Compose.

## Usage

See [the Compose example](examples/compose/) for the manifest, templates and mounts.
Pass variables through Compose `environment` or `env_file`, then run:

```sh
docker compose -f examples/compose/compose.yaml run --rm configs-render
```

Only variables listed in the manifest are substituted (`${NAME}` or `$NAME`).
Missing or empty values fail unless explicitly allowed with `allow_empty`.
JSON and TOML escape string values automatically; text uses literal substitution.
TOML comments and formatting are not preserved. Output files are replaced atomically
with permissions `0600`.

## Layout

- `source/` — Python package and unit tests.
- `docker/` — Dockerfile and container smoke test.
- `examples/compose/` — usage example.
- `.github/` — CI, publishing and dependency updates.

## Development

Requires Python 3.11+.

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -e ./source
.venv/bin/python -m unittest discover -s source/tests -v
docker build -f docker/Dockerfile -t configs-render:local .
python3 docker/tests/smoke_container.py configs-render:local
```

## Releases

Push a `vMAJOR.MINOR.PATCH` tag matching `source/pyproject.toml` to publish
`ghcr.io/<owner>/configs-render:MAJOR.MINOR.PATCH` for amd64 and arm64.
CI runs tests before publishing. Public pulls require a public GHCR package.
