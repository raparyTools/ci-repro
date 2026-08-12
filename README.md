# ci-repro

Reproduce a failed GitHub Actions run locally, without guessing.

```
ci-repro pull https://github.com/OWNER/REPO/actions/runs/123456789
```

pulls the exact workflow that ran, resolves every action to the exact commit
SHA that was actually used, figures out which language runtimes the job set
up and at which versions, and writes out a Docker-based reproduction bundle
you can run with one command. Separately, `ci-repro diagnose` reads the job's
log and tells you *why* it likely failed, using a deterministic rule set --
no LLM, no API key required.

## The problem

"Works on my machine, fails in CI" usually means the CI environment and your
local one have quietly drifted apart: a different OS package version, a
runner image bump, an action that moved forward a minor version, a `matrix:`
combination you didn't think to test locally. Figuring out *which* of these
it was normally means re-reading the workflow YAML by hand, guessing at
versions, and iterating by pushing empty commits to trigger CI again.

`ci-repro` automates the "reconstruct the environment" step so you can
iterate locally instead.

## Install

Not on PyPI yet. Install straight from the repo with [pipx](https://pipx.pypa.io/)
(recommended -- installs into its own isolated venv, and works out of the box
on distros that block plain `pip install` outside a venv, e.g. Arch, Debian
12+, Ubuntu 23.04+):

```
pipx install git+https://github.com/raparyTools/ci-repro.git
```

No pipx? `pip install git+https://github.com/raparyTools/ci-repro.git` works
too, but only inside a venv you've activated yourself -- on the distros above,
`pip` refuses to install into the system Python (PEP 668,
"externally-managed-environment") and that's the right call, not a bug to
work around with `--break-system-packages`.

Or clone the repo and use `./scripts/dev-setup.sh` (see [Development](#development)).

Requires Docker for `run`; `pull` and `diagnose` work without it.
Set `GITHUB_TOKEN` (a plain `read:org`-less classic PAT is enough) to fetch
job logs -- GitHub's logs endpoint requires auth even for public repos, and
without a token you'll also hit the 60 requests/hour anonymous rate limit
fast.

**ci-repro never touches `gh`'s stored login on its own.** Without
`GITHUB_TOKEN` it just runs unauthenticated (rate-limited). If you want the
convenience of reusing an existing `gh auth login`, opt in explicitly with
`CI_REPRO_USE_GH_AUTH=1` -- ci-repro prints a line to stderr every time it
actually uses that token, but the opt-in has to come from you first. Whoever
runs this might have `gh` logged in as an identity they don't want attached
to whatever repo they're pointing ci-repro at, and that's not a call the
tool gets to make for them.

## Usage

### `ci-repro pull <run-url>`

Fetches the run/job, reconstructs the environment, and writes `.ci-repro/`
in the current directory. No Docker required for this step.

```
$ ci-repro pull https://github.com/pytest-dev/pytest/actions/runs/31612461834/job/94167131257
warning: this job depends on ['package'] via `needs:` and downloads an artifact
  from it -- that artifact only exists inside the original run. Place the
  expected files under the workspace yourself before running repro.sh, or the
  download-artifact step will fail.
warning: step 'Test with coverage' skipped: if: 'matrix.use_coverage' evaluated
  false for this job's matrix combination
Wrote reproduction bundle to .ci-repro/
Run: .ci-repro/repro.sh
```

```
.ci-repro/
├── Dockerfile            # ubuntu-latest + detected runtimes, multi-stage COPY
├── docker-compose.yml     # only written if the job has services: containers
├── workflow-snapshot.yml  # the exact job definition at the failing commit
├── environment.json       # everything ci-repro resolved, machine-readable
├── run_steps.sh           # the job's run: steps, matrix-substituted
├── repro.sh               # builds the image and runs run_steps.sh in it
└── README.md              # bundle-specific notes (what could/couldn't be confirmed)
```

Run `.ci-repro/repro.sh` to build and execute it.

### `ci-repro diagnose <run-url>`

No Docker, no image build -- just fetches the log and runs it through a
deterministic pattern set: missing secrets, network failures, timeouts,
`actions/cache` corruption, dependency-version drift, architecture
mismatches, permission errors, disk space, OOM kills, missing runner tools,
flaky-test signatures, race conditions.

```
$ ci-repro diagnose https://github.com/pytest-dev/pytest/actions/runs/31612461834/job/94167131257
Job: build (ubuntu-py310-xdist) (conclusion: failure)

No deterministic pattern matched. This either means the failure is
application-specific (read the log yourself) or the log wording isn't
covered by ci-repro's rule set yet -- PRs welcome.
```

Deliberately honest when nothing matches, rather than forcing a guess --
see [Design notes](#design-notes).

### `ci-repro run <run-url>`

`pull` followed immediately by building the image and executing
`run_steps.sh` inside it.

### As a GitHub Action, on your own failures automatically

Drop this into any job you want an auto-generated repro bundle from:

```yaml
- name: ci-repro on failure
  if: failure()
  uses: raparyTools/ci-repro@main
```

It resolves *this specific job* (not just "some failed job in this run" --
it matches on `RUNNER_NAME`, since a job can't read its own `conclusion`,
let alone its log, from inside itself while still running) and uploads a
`pull` bundle as a workflow artifact you can download and run locally.

**`diagnose` mode needs the job's log, and GitHub only serves a job's log
once that job has finished** -- so inline (`if: failure()` in the same job)
only `pull` (the default) works reliably. For log-based `diagnose`, use a
separate job that `needs:` the target job, so it runs after the target has
actually completed:

```yaml
diagnose-after-completion:
  needs: [build]
  runs-on: ubuntu-latest
  steps:
    - run: pip install git+https://github.com/raparyTools/ci-repro.git
    - env: { GH_TOKEN: "${{ secrets.GITHUB_TOKEN }}", GITHUB_TOKEN: "${{ secrets.GITHUB_TOKEN }}" }
      run: |
        job_id=$(gh api "repos/${GITHUB_REPOSITORY}/actions/runs/${GITHUB_RUN_ID}/jobs" \
          --jq '.jobs[] | select(.name == "build") | .id')
        ci-repro diagnose "${GITHUB_SERVER_URL}/${GITHUB_REPOSITORY}/actions/runs/${GITHUB_RUN_ID}/job/${job_id}"
```

Both patterns are real, working jobs in this repo's own
[`.github/workflows/ci.yml`](.github/workflows/ci.yml) --
`self-diagnose-demo` and `diagnose-after-completion` -- exercised against an
actual deliberate failure on every push, not just YAML-validated.

## What it actually reconstructs

- **The workflow at the exact failing commit**, not the current `HEAD` --
  workflows change, and re-running against today's YAML would silently
  reproduce the wrong thing.
- **Every `uses:` step pinned to a full commit SHA**, resolved through the
  GitHub API at build time, so `actions/checkout@v4` becomes the exact
  commit `v4` pointed at when the run happened.
- **`strategy.matrix`**, including `include:`/`exclude:` semantics -- the job
  API only gives you a rendered name like `build (ubuntu-py310-xdist)`;
  ci-repro expands the full matrix and matches it back to that name to
  recover the actual `matrix.python`, `matrix.os`, etc. values, then
  substitutes them everywhere (`runs-on`, `with:`, `env:`, `run:`).
- **`if:` conditions** referencing `matrix.*` -- steps that wouldn't have run
  for this specific combination are skipped, with a note, not silently
  included.
- **Local composite actions** (`uses: ./.github/actions/foo`) -- these aren't
  resolvable to a SHA (there's nothing external to pin), so ci-repro fetches
  the action definition at the same commit and inlines its steps instead.
- **`services:` containers** (Postgres, Redis, ...) -- written out as a
  `docker-compose.yml` so the job container can reach them the same way it
  would on a GitHub-hosted runner.

## What it can't (yet) do

- **macOS and Windows runners.** `ci-repro` only builds Linux images. If a
  job's `runs-on` resolves to `macos-*` or `windows-*`, it says so explicitly
  in `environment.json` and the bundle README instead of silently handing you
  a wrong-OS reproduction.
- **JavaScript and Docker actions aren't executed**, only composite ones are
  inlined. A step like `actions/setup-python` normally *does* something
  (installs a Python version); ci-repro doesn't run the action itself, it
  infers the resulting language/version from the workflow and provisions it
  in the Dockerfile instead. Steps it truly can't account for (e.g. a
  third-party JS action with side effects `run:` steps depend on) show up as
  an explicit placeholder line in `run_steps.sh`, not a silent gap.
- **Artifacts from other jobs** (`needs:` + `actions/download-artifact`)
  aren't fetched -- they only exist inside the original run's storage.
  ci-repro flags the dependency; you provide the files.
- **Log-derived facts (runner image, tool versions) are heuristic.** GitHub
  doesn't expose this as structured data, only as free text in the job log
  whose exact wording isn't a stable contract. Treat `environment.json`'s
  `log_facts` as a hint to sanity-check the generated Dockerfile against, not
  as ground truth.

If you hit one of these, `ci-repro diagnose` and the bundle's warnings should
at least tell you clearly what wasn't reconstructed, rather than you finding
out by way of a confusing unrelated error thirty seconds into `repro.sh`.

## Design notes

**Line-count and cleverness aren't the goal; not lying to you is.** Every
place ci-repro can't be sure -- an unresolvable `if:` context, a log line
whose format might change, an action it can't execute -- it says so instead
of quietly proceeding on a guess. `diagnose` returning "no match" is a
correct result, not a bug, when nothing in the rule set actually explains the
failure.

## Development

```
./scripts/dev-setup.sh      # venv + editable install + dev deps
pytest tests/               # 56 tests, no network access needed
ruff check src/ tests/
GITHUB_TOKEN=$(gh auth token) ./scripts/smoke-test.sh   # live check against a real run
```

## License

MIT, see [LICENSE](LICENSE).
