# Adopting the organization CI router

How an `n0safe-labs` repository routes its CI through the shared runner selectors.
Reference example: `n0safe-labs/deployer` `.github/workflows/ci.yml` (branch `rewrite-v3`).

Shared workflows live in this repo:

- `.github/workflows/ci-router-select.yml`
- `.github/workflows/ci-router-release.yml`

Pin both to the same commit SHA. Do not use `@main`.

## Pattern

```yaml
permissions:
  contents: read

jobs:
  route:
    permissions:
      contents: read
      id-token: write
    uses: n0safe-labs/.github/.github/workflows/ci-router-select.yml@66c2f5f3b1f4b194aa86ba0b65b99e6b85280139
    with:
      profile: linux-2cpu
      required_jobs: '1'
    secrets:
      CI_ROUTER_CF_ACCESS_CLIENT_ID: ${{ secrets.CI_ROUTER_CF_ACCESS_CLIENT_ID }}
      CI_ROUTER_CF_ACCESS_CLIENT_SECRET: ${{ secrets.CI_ROUTER_CF_ACCESS_CLIENT_SECRET }}

  test:
    needs: route
    runs-on: ${{ needs.route.outputs.selected_runner }}
    steps:
      - uses: actions/checkout@v4
      - run: make test

  # Or, for a reusable workflow that takes the decision as inputs:
  # verification:
  #   needs: route
  #   uses: ./.github/workflows/ci-verification.yml
  #   with:
  #     selected_runner: ${{ needs.route.outputs.selected_runner }}
  #     selected_kind: ${{ needs.route.outputs.selected_kind }}

  release:
    needs: [route, test]
    if: always()
    permissions:
      contents: read
      id-token: write
    uses: n0safe-labs/.github/.github/workflows/ci-router-release.yml@66c2f5f3b1f4b194aa86ba0b65b99e6b85280139
    with:
      lease_id: ${{ needs.route.outputs.lease_id }}
    secrets:
      CI_ROUTER_CF_ACCESS_CLIENT_ID: ${{ secrets.CI_ROUTER_CF_ACCESS_CLIENT_ID }}
      CI_ROUTER_CF_ACCESS_CLIENT_SECRET: ${{ secrets.CI_ROUTER_CF_ACCESS_CLIENT_SECRET }}
```

- One `route` job per workflow, calling `ci-router-select.yml@66c2f5f3b1f4b194aa86ba0b65b99e6b85280139`
  with `profile: linux-2cpu`, `required_jobs: '1'`, and the org secrets
  `CI_ROUTER_CF_ACCESS_CLIENT_ID` / `CI_ROUTER_CF_ACCESS_CLIENT_SECRET`.
- Every provider-backed job has `needs: route` and
  `runs-on: ${{ needs.route.outputs.selected_runner }}`. Jobs that branch on provider
  kind (e.g. Blacksmith cache steps) read `${{ needs.route.outputs.selected_kind }}`.
- The `release` job has `if: always()`, `needs` listing every job including `route`,
  `permissions: { contents: read, id-token: write }`, and calls
  `ci-router-release.yml@66c2f5f3b1f4b194aa86ba0b65b99e6b85280139` with
  `lease_id: ${{ needs.route.outputs.lease_id }}`.

## Rules

- No provider-selection logic in consuming repositories. Select once in `route`; the router owns the decision.
- No fallback execution. If selection fails, no job runs on another runner; do not add a duplicate job on a second provider.
- CI of the ci-runner control-plane repo stays GitHub-hosted. The router does not route itself.
- Required PR checks may not depend on the router being online unless the repository owner explicitly accepts that failure mode.
- Do not modify the shared `ci-router-select.yml` / `ci-router-release.yml` from an adopter PR.
