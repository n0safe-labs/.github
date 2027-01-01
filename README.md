# `n0safe-labs/.github`

Org profile and the shared CI catalog: org-level workflows, and one prefab per repetitive **step**.

## The rule

Repositories of the org are not the same everywhere — one is Bun, one is pnpm, one is Rust, one just ships
Docker. A reusable *workflow* owns a whole job, so the moment one repository needs an extra step the shared
file has to grow a flag for everyone. So:

- **steps** are shared, as actions, one per piece of work;
- **jobs** are written by the repository that owns them, composed from those actions;
- reusable **workflows** exist too, one per stack, as a convenience for repositories that want no pipeline of
  their own. They are thin wrappers over the same actions, so dropping one level down costs nothing.

## Actions

| Action | What it does | Inputs that matter |
| --- | --- | --- |
| [`fetch-base`](actions/fetch-base/action.yml) | fetches `origin/<base>` so diffs and `turbo --filter ...[origin/<base>]` work | `base-ref` |
| [`setup-bun`](actions/setup-bun/action.yml) | installs Bun, caches it, installs from `bun.lock` | `bun-version`, `working-directory`, `frozen-lockfile`, `install`, `node-auth-token` |
| [`setup-node`](actions/setup-node/action.yml) | installs Node, enables npm/pnpm/yarn, caches the store, installs from the lockfile | `node-version`, `package-manager`, `working-directory`, `frozen-lockfile`, `node-auth-token`, `registry-url`, `scope` |
| [`setup-rust`](actions/setup-rust/action.yml) | installs the toolchain, components and targets, caches the cargo registry and `target/` | `toolchain`, `components`, `targets`, `working-directory`, `cache` |
| [`cache-restore`](actions/cache-restore/action.yml) | restores a cache under a `prefix` (`turbo`, `next`, `target`, anything) | `paths`, `prefix` |
| [`save-cache`](actions/save-cache/action.yml) | saves the same cache; last step of a job with `if: always()` | `paths`, `prefix` |
| [`changed-paths`](actions/changed-paths/action.yml) | gates a job on a subdirectory: `if: steps.changed.outputs.matched == 'true'` | `base-ref`, `paths` |

Checkout stays in the job: a shared action must not decide the ref.

## Organization CI runner selection (`ci-router-select` + `ci-router-release`)

`ci-router-select.yml` asks the ROCK Pi control plane (`ci-router.sebille.dev`) for exactly one runner
for the whole workflow run, authenticated with GitHub OIDC and Cloudflare Access. It reserves capacity
atomically. Call it once in a top-level `route` job and pass `selected_runner`/`selected_kind` to every
provider-backed job:

```yaml
jobs:
  route:
    permissions: { contents: read, id-token: write }
    uses: n0safe-labs/.github/.github/workflows/ci-router-select.yml@<sha>
    with: { profile: linux-2cpu, required_jobs: '3' }
    secrets:
      CI_ROUTER_CF_ACCESS_CLIENT_ID: ${{ secrets.CI_ROUTER_CF_ACCESS_CLIENT_ID }}
      CI_ROUTER_CF_ACCESS_CLIENT_SECRET: ${{ secrets.CI_ROUTER_CF_ACCESS_CLIENT_SECRET }}

  work:
    needs: route
    runs-on: ${{ needs.route.outputs.selected_runner }}

  release:
    if: always()
    needs: [route]
    permissions: { contents: read, id-token: write }
    uses: n0safe-labs/.github/.github/workflows/ci-router-release.yml@<sha>
    with: { lease_id: '${{ needs.route.outputs.lease_id }}' }
    secrets:
      CI_ROUTER_CF_ACCESS_CLIENT_ID: ${{ secrets.CI_ROUTER_CF_ACCESS_CLIENT_ID }}
      CI_ROUTER_CF_ACCESS_CLIENT_SECRET: ${{ secrets.CI_ROUTER_CF_ACCESS_CLIENT_SECRET }}
```

The release job is idempotent and runs `if: always()` so failures and cancellations free the slot; the
router also expires abandoned leases and can release from a signed `workflow_run` webhook.

## Pipelines per stack

Each of these is a repository's whole `.github/workflows/ci.yml`, not a recommendation of a directory layout.

**Bun + Turborepo**

```yaml
jobs:
  checks:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
        with: { fetch-depth: 0 }
      - uses: n0safe-labs/.github/actions/fetch-base@main
      - uses: n0safe-labs/.github/actions/setup-bun@main
      - uses: n0safe-labs/.github/actions/cache-restore@main
        with: { paths: .turbo-cache, prefix: turbo }
      - run: bunx turbo run build type-check test --filter="//" --filter="...[origin/main]"
      - if: always()
        uses: n0safe-labs/.github/actions/save-cache@main
        with: { paths: .turbo-cache, prefix: turbo }
```

**Node + pnpm, one app in a monorepo**

```yaml
on:
  push: { branches: [main] }
  pull_request:
jobs:
  web:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
        with: { fetch-depth: 0 }
      - uses: n0safe-labs/.github/actions/fetch-base@main
      - uses: n0safe-labs/.github/actions/changed-paths@main
        id: changed
        with: { paths: apps/web/** }
      - uses: n0safe-labs/.github/actions/setup-node@main
        if: steps.changed.outputs.matched == 'true'
        with: { package-manager: pnpm, working-directory: apps/web }
      - if: steps.changed.outputs.matched == 'true'
        run: pnpm test
        working-directory: apps/web
```

**Rust**

```yaml
jobs:
  ci:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - uses: n0safe-labs/.github/actions/setup-rust@main
        with: { toolchain: stable, components: clippy,rustfmt }
      - run: cargo clippy --all-targets -- -D warnings
      - run: cargo test --workspace
```

**None of the above** (Docker, Python, a Makefile) — write the steps. Nothing in this repository assumes a
stack, and a job can ignore every action above.

## Reusable workflows

One per stack, for a repository that wants no pipeline of its own. Same contract: commands as input, a
`paths` filter, a working directory.

| Workflow | Inputs |
| --- | --- |
| [`bun-ci.yml`](.github/workflows/bun-ci.yml) | `scripts`, `working-directory`, `frozen-lockfile`, `bun-version`, `if-present`, `turbo-cache`, `paths`, `base-ref` |
| [`node-ci.yml`](.github/workflows/node-ci.yml) | `commands`, `node-version`, `package-manager`, `working-directory`, `frozen-lockfile`, `paths`, `base-ref` |
| [`rust-ci.yml`](.github/workflows/rust-ci.yml) | `commands`, `toolchain`, `components`, `working-directory`, `paths`, `base-ref` |

```yaml
jobs:
  ci:
    uses: n0safe-labs/.github/.github/workflows/node-ci.yml@main
    with:
      package-manager: pnpm
      working-directory: apps/web
      paths: |
        apps/web/**
        packages/shared/**
```

`paths` is the filter: the job starts, checks what changed, and skips its own work when nothing it watches
was touched. Use it when one repository hosts several things that must not rebuild each other.

## Access

Every repository of the org can read these (`Settings → Actions → Access: organization`). Pinning `@main`
follows every change here; pin a commit SHA when a repository must not move.


## Organization CI router

Provider-backed jobs should make one provider decision at the top level of the
workflow, then pass that same decision to all reusable execution workflows.
The selector runs as a small GitHub-hosted control job; the build/test workloads
run only on the selected provider. Do not add a second execution job that
repeats the same work on another runner.

The selector requests a short-lived GitHub OIDC token with audience
`urn:n0safe:ci-router`, authenticates to Cloudflare Access with the organization
secrets `CI_ROUTER_CF_ACCESS_CLIENT_ID` and
`CI_ROUTER_CF_ACCESS_CLIENT_SECRET`, and calls
`https://ci-router.sebille.dev/v1/route`. The ROCK Pi verifies the caller's
organization/repository identity and pinned reusable-workflow identity, then
returns one `selected_runner` and one `selected_kind` based on a fresh
provider-health snapshot.

Example top-level integration:

```yaml
permissions:
  contents: read
  packages: read

jobs:
  route:
    uses: n0safe-labs/.github/.github/workflows/ci-router-select.yml@<PINNED_SHA>
    permissions:
      contents: read
      id-token: write
    with:
      profile: linux-2cpu
    secrets:
      CI_ROUTER_CF_ACCESS_CLIENT_ID: ${{ secrets.CI_ROUTER_CF_ACCESS_CLIENT_ID }}
      CI_ROUTER_CF_ACCESS_CLIENT_SECRET: ${{ secrets.CI_ROUTER_CF_ACCESS_CLIENT_SECRET }}

  verification:
    needs: route
    uses: ./.github/workflows/verification.yml
    with:
      selected_runner: ${{ needs.route.outputs.selected_runner }}
      selected_kind: ${{ needs.route.outputs.selected_kind }}
```

All downstream reusable workflows receive the same decision as inputs. The
Cloudflare service-token credentials are passed only to the route job. Missing
secrets, OIDC failures, Tunnel/DNS failures, invalid identity claims, stale
health data, and an absence of healthy providers fail the selector; no
workload is scheduled on an arbitrary runner.

The current provider registry selects between Blacksmith
(`blacksmith-2vcpu-ubuntu-2604`) and GitHub-hosted (`ubuntu-latest`). Blacksmith
public component health is monitored centrally. Its organization spend-limit
eligibility is a separate manual gate because the public status API does not
expose account-specific spend limits. A public status page cannot reserve a
runner or guarantee capacity for a future job, so unexpected post-decision
scheduler failures still fail that job rather than launching duplicate CI.

TanStack Source is a separate CI forge and runner-app contract, not a GitHub
Actions runner label. Its adapter is a separate future integration.

Pin this reusable workflow to a full commit SHA. The router validates the
organization owner ID and the called workflow's repository, path, and SHA.
