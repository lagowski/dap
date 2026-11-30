# Run it yourself

You generated a pipeline and downloaded its bundle (a `.zip`, or a
`*.pipeline-bundle.json` file). One Docker command starts DAP on your machine with
that pipeline loaded. You need no DAP knowledge, no database and no account with us.

What you need:

- Docker (Docker Desktop on macOS and Windows; Docker Engine on Linux).
- Your own model provider key: `ANTHROPIC_API_KEY` or `OPENAI_API_KEY`. The key
  stays on your machine and is sent only to that provider.

The image `ghcr.io/lagowski/dap-run` runs on `linux/amd64` and `linux/arm64`
(Apple silicon Macs included). Replace `<version>` with a released version, or use
`latest`.

## Start it

Open a terminal in the folder that holds `bundle.zip`.

### Linux

```bash
docker run --rm -p 8080:8080 \
  -e ANTHROPIC_API_KEY="$ANTHROPIC_API_KEY" \
  -v "$PWD/bundle.zip:/bundle.zip:ro" \
  -v dap-data:/data \
  ghcr.io/lagowski/dap-run:<version>
```

### macOS

```bash
docker run --rm -p 8080:8080 \
  -e ANTHROPIC_API_KEY="$ANTHROPIC_API_KEY" \
  -v "$PWD/bundle.zip:/bundle.zip:ro" \
  -v dap-data:/data \
  ghcr.io/lagowski/dap-run:<version>
```

### Windows

In PowerShell:

```powershell
docker run --rm -p 8080:8080 `
  -e ANTHROPIC_API_KEY=$env:ANTHROPIC_API_KEY `
  -v "${PWD}\bundle.zip:/bundle.zip:ro" `
  -v dap-data:/data `
  ghcr.io/lagowski/dap-run:<version>
```

The terminal prints the login and the address of your pipeline:

```text
dap-run | imported pipeline 7f3c... from hello.pipeline-bundle.json
dap-run | open http://localhost:8080/pipelines/7f3c...
dap-run | DAP is running on http://localhost:8080
dap-run | log in with  email: you@dap.local   password: <printed token>
```

Open the link, log in with that email and password, and press **Run**.

Is your bundle a JSON file instead of a zip? Mount it as `/bundle.json`:
`-v "$PWD/my.pipeline-bundle.json:/bundle.json:ro"`.

## Settings

| Variable | What it does |
|---|---|
| `ANTHROPIC_API_KEY` | Your Anthropic key, for pipelines that call Claude. |
| `OPENAI_API_KEY` | Your OpenAI key, for pipelines that call OpenAI models. |
| `DAP_RUN_BUNDLE` | The bundle path inside the container, if not `/bundle.zip` or `/bundle.json`. |
| `DAP_RUN_EMAIL` | The login email (default `you@dap.local`). |
| `DAP_RUN_PORT` | The port inside the container (default `8080`). Change the `-p` mapping too. |

Port 8080 already in use on your machine? Map another one: `-p 9090:8080`, then
open `http://localhost:9090`.

## Where things go

- `/data` holds everything DAP keeps: the SQLite database (`/data/state.db`) with
  your runs, their state, logs and costs, plus the login (`/data/.dap-run/login`).
  The commands above keep it in the Docker volume `dap-data`, so runs and the same
  login survive restarts (`docker volume rm dap-data` deletes them). Without that
  `-v`, `--rm` deletes it all when the container stops. The container runs as user
  ID 1000: on Linux, a folder you mount instead must be writable by that user.
- `/work` is the folder a pipeline's own files are read from and written to. To run
  a pipeline on your files, mount a folder there: `-v "$PWD/work:/work"`
  (PowerShell: `-v "${PWD}\work:/work"`).
- Run results are also on each run's page in the dashboard.

## Stop and upgrade

- Stop: press `Ctrl+C` in the terminal, or `docker stop <container>`.
- Upgrade: `docker pull ghcr.io/lagowski/dap-run:<new version>` and start it again
  with the same `/data` mount. The database is migrated on start. A bundle that was
  already imported is not imported twice; a changed bundle is imported as new.

## Privacy

The container sends no telemetry and calls no server of ours. The only outbound
calls are the ones your pipeline makes: to your model provider with your key, and
to any service a node of the pipeline names (a GitHub step, for example). The
engine listens inside the container only; the dashboard on port 8080 is the one
published port.

## Build the image from a checkout

```bash
docker build -t dap-base .
docker build -f docker/dap-run/Dockerfile --build-arg DAP_BASE_IMAGE=dap-base -t dap-run .
DAP_RUN_IMAGE=dap-run DAP_RUN_REQUIRE=1 uv run pytest -q tests/test_dap_run_image.py
```

The test starts the image with `examples/run-it-yourself` on a Docker network
with no route out, next to a stub model provider, runs the pipeline and checks its
result came from that stub. CI builds and tests it on every pull request that
touches it, and publishes `dap-run` for both architectures after each release
(`.github/workflows/dap-run-image.yml`).
