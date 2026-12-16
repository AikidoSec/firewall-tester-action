# Firewall Tester Action

Internal validation framework for Aikido firewall agents. Tests are orchestrated
with Docker Compose: a shared mock core, PostgreSQL database, and suite runner
coordinate an isolated demo-app service for every selected test.

## Usage

Run the full server test suite with the composite action:

```yaml
jobs:
  run-firewall-test:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1 # v7.0.1
        with:
          persist-credentials: false

      - uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1 # v7.0.1
        with:
          persist-credentials: false
          repository: Aikido-demo-apps/zen-demo-nodejs
          path: ./zen-demo
          ref: main

      - uses: AikidoSec/firewall-tester-action@main
        with:
          dockerfile_path: ./zen-demo/Dockerfile
          app_port: 3000
          build_args: |
            AGENT_VERSION=1.2.3
          skip_tests: test-stored-ssrf
```

Set `test_name` or `run_tests` to run a smaller subset. Each test has a
15-minute timeout. On Linux, the summary also shows CPU time and peak memory for
each app, including startup.

### CPU flame graphs

Add this label to a test's service in its `compose.yml` to profile it on Linux.
Profiling is off by default.

```yaml
labels:
  profile: true
```

Only `test-performance` enables it. The default `all` suite skips this
benchmark. Run it with `test_name: test-performance`.

Click **CPU flame graph** below the test counts or the test's **CPU time** to
download the HTML report. **Measured requests** combines 400 requests per
completed workload. Select **Warmup** to inspect about 20 seconds of benchmark
traffic separately. Both views exclude app startup.

## Inputs

| Name                       | Description                                                     |
| -------------------------- | --------------------------------------------------------------- |
| `dockerfile_path`          | Path to the Dockerfile with the Aikido agent installed          |
| `test_name`                | Optional single test directory under `server_tests`             |
| `run_tests`                | Optional comma-separated list of tests to run                   |
| `test_suite`               | Comma-separated test suites (default: `all`)                    |
| `skip_tests`               | Optional comma-separated list of tests to skip                  |
| `build_args`               | Optional newline-separated Docker build args for the demo image |
| `app_port`                 | Port exposed by the application during Docker runtime           |
| `max_parallel_tests`       | Maximum apps running their tests at the same time (default: 20) |
| `config_propagation_delay` | Config propagation delay after delivery (default: 1 second)     |
| `app_env_file`             | Optional env file passed to the application service             |
| `app_env_file_2`           | Optional second env file passed to the application service      |

## Running Locally

Each test starts its app, runs in the shared runner, and stops its app before
the next test takes that slot. Supporting services stay up for the suite.

Clone a demo app into `./zen-demo`:

```sh
git clone git@github.com:Aikido-demo-apps/zen-demo-nodejs.git zen-demo
```

### macOS and Linux

Run the full test suite using the same Compose path as the action:

```sh
DOCKERFILE_PATH=./zen-demo/Dockerfile \
APP_PORT=3000 \
bash ./scripts/run-compose-tests.sh
```

Set `TEST_NAME=test-sql-injection` to run one test, or `TEST_SUITE=ssrf` to run
a focused suite.

On Linux, set `TEST_NAME=test-performance` to run the benchmark. The script
prints the path to the HTML report.

Turn off ProtonVPN before running the suite. It is known to interfere with
Docker networking and container DNS resolution.

### Windows

On Windows, use the PowerShell wrapper:

```powershell
.\scripts\run-compose-tests.ps1 `
  -DockerfilePath .\zen-demo\Dockerfile `
  -AppPort 3000
```

Add `-TestName test-sql-injection` to run one test, or `-TestSuite ssrf` to run
a focused suite.

The PowerShell wrapper calls Git Bash, which must be installed and available.
ProtonVPN is especially likely to interfere with Windows container networking,
so turn it off before running the suite.

## Test Suites

Suites are Docker Compose profiles. Tests can belong to more than one suite.

| Suite              | Tests                                                      |
| ------------------ | ---------------------------------------------------------- |
| `all`              | All tests supported by the standard demo-app contract      |
| `attacks`          | Injection, traversal, wave attack, outbound and SSRF tests |
| `ssrf`             | Direct and stored SSRF tests                               |
| `policies`         | Rate limiting, IP, country, bypass and protection policies |
| `core-integration` | Core connectivity, authentication and telemetry            |
| `php-control`      | PHP/Apache installation and process lifecycle tests        |

The `php-control` suite requires the specialized controllable PHP/Apache demo
app and is not included in `all`.
