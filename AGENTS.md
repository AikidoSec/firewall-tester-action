# Firewall Tester Action

These tests run against multiple Zen agents. Check the relevant
[Zen spec](https://github.com/AikidoSec/zen-specs) before adding a shared
assertion. If a demo fails, check which agent version it installed before
changing the expectation.

## Adding a server test

- Start from a similar test in `server_tests/`. Match the directory name,
  Compose service name, database name and `AIK_RUNTIME_1_<test-name>` token
  suffix so the runner and app use the same fixtures.
- Include the service in the root `compose.yml`. Standard tests inherit `all`
  from `app-template`. Add the relevant focused profile from the README.
- Account for the initial `GET /` that `run_suite.py` sends before running a
  standard test. It can affect request counts and route discovery.
- Use the helpers in `testlib.py` and `core_api.py` to wait for events,
  heartbeats and config delivery. Agent refresh intervals vary.

## Checking changes

- Follow the README to run the changed test against a demo app. Check suite
  membership separately. Selecting a test by name activates every profile, so it
  can pass locally even when its focused suite omits it.
- Read the test's row in each relevant CI job summary. The demo jobs set
  `ignore_failures: true`, so a green job can contain failed tests.
- After editing `src/coremock/`, run `npm ci` and `npm run bundle:core` from the
  repo root. Include the regenerated `dist/coremock.cjs` in the change. Run
  `npm run format:check` to match CI.

## Keeping this file useful

If you discover a command, convention or pitfall that would have saved you time,
add it here. Keep it short, general and relevant to future changes. Avoid
PR-specific details.
