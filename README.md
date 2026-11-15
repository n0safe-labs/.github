# `n0safe-labs/.github`

Org profile and the shared CI building blocks.

## What is shared, and what is not

Products are not the same everywhere: a product needs its own steps, its own runner, its own services, its
own publish. A reusable *workflow* takes the whole job away from the caller, so one product's extra step
forces a change on every caller. That is how a set of repos ends up with byte-identical pipelines that
cannot diverge.

So only the repetitive **steps** are shared, as composite actions. Jobs stay in the calling repository.

| Action | What it does |
| --- | --- |
| [`actions/setup-env`](actions/setup-env/action.yml) | fetch the base branch, install Bun, cache and install from `bun.lock`, restore the Turborepo cache. Inputs: `working-directory`, `bun-version`, `frozen-lockfile`, `base-ref`, `turbo-cache`, `node-auth-token` |
| [`actions/save-cache`](actions/save-cache/action.yml) | write the Turborepo cache; last step of a job with `if: always()` |

## A pipeline that is yours

```yaml
# .github/workflows/ci.yml in any repository of the org
name: ci
on:
  push: { branches: [main] }
  pull_request:

permissions:
  contents: read
  packages: read

jobs:
  test:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
        with: { fetch-depth: 0 }
      - uses: n0safe-labs/.github/actions/setup-env@main
      - run: bun run type-check
      - run: bun run test
      - if: always()
        uses: n0safe-labs/.github/actions/save-cache
```

Add, remove or reorder steps freely; that file is the product's. A product that is not a Bun project skips
the prefab entirely and writes its own steps — nothing in this repository assumes otherwise.

Repositories that deliberately want no pipeline of their own can still call
[`bun-ci.yml`](.github/workflows/bun-ci.yml): one `uses:` line, no control over the steps. It is a
convenience, not the intended shape.

## Access

The composite actions are readable by every repository of the org (`Settings → Actions → Access:
organization`). Pinning `@main` follows every change here; pin a commit SHA instead when a repository must
not move.
