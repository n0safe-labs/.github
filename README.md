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

Jobs that need organization-wide provider selection can call the shared
`ci-router-select.yml` reusable workflow before their execution job. The router
runs on GitHub-hosted infrastructure, requests a short-lived GitHub OIDC token,
authenticates to the organization's Cloudflare Access application with the
organization-level `CI_ROUTER_CF_ACCESS_CLIENT_ID` and
`CI_ROUTER_CF_ACCESS_CLIENT_SECRET` secrets, and asks the n0safe CI Router for
an approved runner profile.

```yaml
permissions:
  contents: read
  id-token: write

jobs:
  runner:
    uses: n0safe-labs/.github/.github/workflows/ci-router-select.yml@<PINNED_SHA>
    with:
      profile: linux-2cpu
    secrets:
      CI_ROUTER_CF_ACCESS_CLIENT_ID: ${{ secrets.CI_ROUTER_CF_ACCESS_CLIENT_ID }}
      CI_ROUTER_CF_ACCESS_CLIENT_SECRET: ${{ secrets.CI_ROUTER_CF_ACCESS_CLIENT_SECRET }}

  build:
    needs: runner
    runs-on: ${{ needs.runner.outputs.primary_runner }}
    steps:
      - run: echo "Selected provider: ${{ needs.runner.outputs.primary_kind }}"
```

The reusable workflow validates its response against an explicit runner-label
allowlist. **Dispatcher availability is mandatory:** missing organization
secrets, unavailable GitHub OIDC, a Cloudflare/Tunnel connection failure, a
non-200 response, an authorization rejection, or an invalid decision document
fails the selector job with an error annotation and a job summary. Downstream
execution jobs are blocked. There is no silent direct-to-GitHub bypass when
the dispatcher cannot be reached.

The `fallback_runner` output is only a candidate returned by a successful
router decision. A caller may use it for an explicit provider-startup fallback
after the dispatcher has successfully selected a primary provider. This does
not apply to router, Tunnel, authentication, or decision-validation failures.

The router only issues a provider decision; it does not execute jobs, build
artifacts, or silently retry failed tests. Pin this workflow to a full commit
SHA. The router validates the organization owner ID and the called workflow's
repository, path, and SHA, not merely the caller repository name.
