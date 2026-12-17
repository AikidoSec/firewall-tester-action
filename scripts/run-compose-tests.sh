#!/usr/bin/env bash
set -euo pipefail

command="${1:-run}"
if [ "$command" = "--cleanup" ]; then
  command="cleanup"
fi
if [ "$command" != "run" ] && [ "$command" != "cleanup" ]; then
  echo "Usage: run-compose-tests.sh [run|cleanup]" >&2
  exit 2
fi

script_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
action_path="${GITHUB_ACTION_PATH:-$(cd "$script_dir/.." && pwd)}"
test_source_ref="${TEST_SOURCE_REF:-${GITHUB_ACTION_REF:-}}"
if [ -e "$action_path/.git" ]; then
  test_source_ref="$(git -C "$action_path" rev-parse HEAD 2>/dev/null || echo "$test_source_ref")"
fi
export TEST_SOURCE_URL=""
if [ -n "$test_source_ref" ]; then
  export TEST_SOURCE_URL="https://github.com/AikidoSec/firewall-tester-action/blob/$test_source_ref/server_tests"
fi

dockerfile_path="${DOCKERFILE_PATH:-${INPUT_DOCKERFILE_PATH:-}}"
if [ -z "$dockerfile_path" ]; then
  echo "DOCKERFILE_PATH must point to the demo app Dockerfile" >&2
  exit 2
fi

APP_ENV_FILE="${APP_ENV_FILE:-}"
APP_ENV_FILE_2="${APP_ENV_FILE_2:-}"
APP_PORT="${APP_PORT:-8080}"
BUILD_ARGS="${BUILD_ARGS:-}"
CONFIG_PROPAGATION_DELAY="${CONFIG_PROPAGATION_DELAY:-1}"
IGNORE_FAILURES="${IGNORE_FAILURES:-false}"
MAX_PARALLEL_TESTS="${MAX_PARALLEL_TESTS:-20}"
RUN_TESTS="${RUN_TESTS:-}"
RUNNER_TEMP="${RUNNER_TEMP:-$action_path/.tmp}"
SKIP_TESTS="${SKIP_TESTS:-}"
STARTUP_TIMEOUT="${STARTUP_TIMEOUT:-600}"
TEST_NAME="${TEST_NAME:-}"
TEST_SUITE="${TEST_SUITE:-all}"

if ! [[ "$MAX_PARALLEL_TESTS" =~ ^[1-9][0-9]*$ ]]; then
  echo "MAX_PARALLEL_TESTS must be a positive integer" >&2
  exit 2
fi

if ! [[ "$CONFIG_PROPAGATION_DELAY" =~ ^[0-9]+$ ]]; then
  echo "CONFIG_PROPAGATION_DELAY must be a non-negative integer" >&2
  exit 2
fi

if [ "$IGNORE_FAILURES" != "true" ] && [ "$IGNORE_FAILURES" != "false" ]; then
  echo "IGNORE_FAILURES must be true or false" >&2
  exit 2
fi

export container_os
container_os="$(docker info --format '{{.OSType}}')"
if [ "$container_os" = "windows" ]; then
  compose_env_file="${COMPOSE_ENV_FILE:-$action_path/compose.windows.env}"
else
  compose_env_file="${COMPOSE_ENV_FILE:-$action_path/compose.linux.env}"
fi
compose_file="${COMPOSE_FILE:-$action_path/compose.yml}"

compose_path() {
  local path="$1"
  if [ "$container_os" = "windows" ] && command -v cygpath >/dev/null 2>&1; then
    cygpath -w "$path"
  else
    printf '%s\n' "$path"
  fi
}

normalize_env_file() {
  local file_path="$1"
  if [ -n "$file_path" ]; then
    compose_path "$(cd "$(dirname "$file_path")" && pwd)/$(basename "$file_path")"
  else
    compose_path "$action_path/server_tests/empty.env"
  fi
}

trim() {
  local value="$1"
  value="${value#"${value%%[![:space:]]*}"}"
  value="${value%"${value##*[![:space:]]}"}"
  printf '%s\n' "$value"
}

join_by_comma() {
  local IFS=,
  printf '%s' "$*"
}

demo_context="$(dirname "$dockerfile_path")"
demo_context_absolute="$(cd "$demo_context" && pwd)"
export DEMO_CONTEXT="$(compose_path "$demo_context_absolute")"
export DEMO_DOCKERFILE="$(basename "$dockerfile_path")"
export APP_ENV_FILE="$(normalize_env_file "$APP_ENV_FILE")"
export APP_ENV_FILE_2="$(normalize_env_file "$APP_ENV_FILE_2")"
export APP_PORT CONFIG_PROPAGATION_DELAY STARTUP_TIMEOUT

if [ -z "${COMPOSE_PROJECT_NAME:-}" ]; then
  if [ -n "$TEST_NAME" ]; then
    export COMPOSE_PROJECT_NAME="$TEST_NAME"
  else
    export COMPOSE_PROJECT_NAME="firewall-tester-action"
  fi
fi
export DEMO_IMAGE="${DEMO_IMAGE:-firewall-tester-action-demo-$COMPOSE_PROJECT_NAME}"

mkdir -p "$RUNNER_TEMP"
runner_temp_absolute="$(cd "$RUNNER_TEMP" && pwd)"
results_dir="$runner_temp_absolute/compose-suite-results"
export RUNNER_TEMP_COMPOSE="$(compose_path "$results_dir")"

active_test_profile="$TEST_SUITE"
if [ -n "$TEST_NAME" ] || [ -n "$RUN_TESTS" ]; then
  active_test_profile="*"
fi

compose=(
  docker compose
  --parallel "$MAX_PARALLEL_TESTS"
  --profile "$active_test_profile"
  --env-file "$compose_env_file"
  -f "$compose_file"
)

all_services="$("${compose[@]}" config --services)"
available_tests=()
while IFS= read -r service; do
  if [ -f "$action_path/server_tests/$service/test.py" ]; then
    available_tests+=("$service")
  fi
done < <(sort <<< "$all_services")
if [ "$active_test_profile" != "*" ] && [ "${#available_tests[@]}" -eq 0 ]; then
  echo "Unknown test suite: $TEST_SUITE" >&2
  echo "Available suites:" >&2
  "${compose[@]}" config --profiles | grep -Fvx build >&2
  exit 2
fi

cleanup_compose_project() {
  "${compose[@]}" down --timeout 10 -v --remove-orphans || true
}

print_compose_diagnostics() {
  local container_ids=()
  local network_ids=()

  echo "Compose suite did not complete; collecting container diagnostics" >&2
  "${compose[@]}" ps -a || true
  docker ps -a --no-trunc \
    --filter "label=com.docker.compose.project=$COMPOSE_PROJECT_NAME" || true

  mapfile -t container_ids < <("${compose[@]}" ps -a -q 2>/dev/null || true)
  if [ "${#container_ids[@]}" -gt 0 ]; then
    docker inspect \
      --format 'ID={{.Id}} Name={{.Name}} Status={{.State.Status}} ExitCode={{.State.ExitCode}} Error={{json .State.Error}}' \
      "${container_ids[@]}" || true
  fi

  mapfile -t network_ids < <(
    docker network ls -q \
      --filter "label=com.docker.compose.project=$COMPOSE_PROJECT_NAME"
  )
  if [ "${#network_ids[@]}" -gt 0 ]; then
    docker network inspect \
      --format 'ID={{.Id}} Name={{.Name}} Containers={{json .Containers}}' \
      "${network_ids[@]}" || true
  fi
}

is_skipped_test() {
  local expected="$1"
  local candidate
  for candidate in "${skip_test_names[@]}"; do
    candidate="$(trim "$candidate")"
    if [ "$candidate" = "$expected" ]; then
      return 0
    fi
  done
  return 1
}

selected_tests=()
skip_test_names=()
IFS=',' read -ra skip_test_names <<< "$SKIP_TESTS"

for skipped_test in "${skip_test_names[@]}"; do
  skipped_test="$(trim "$skipped_test")"
  if [ -n "$skipped_test" ] && ! [[ "$skipped_test" =~ ^(test|control-test)-[a-z0-9-]+$ && -f "$action_path/server_tests/$skipped_test/test.py" ]]; then
    echo "Unknown skipped test: $skipped_test. Use hyphenated test names, for example test-ssrf." >&2
    exit 2
  fi
done

add_selected_test() {
  local test_name="$1"
  if ! printf '%s\n' "${available_tests[@]}" | grep -Fxq "$test_name"; then
    echo "Unknown test: $test_name" >&2
    exit 2
  fi
  selected_tests+=("$test_name")
}

if [ -n "$TEST_NAME" ]; then
  add_selected_test "$TEST_NAME"
elif [ -n "$RUN_TESTS" ]; then
  requested_tests=()
  IFS=',' read -ra requested_tests <<< "$RUN_TESTS"
  for requested_test in "${requested_tests[@]}"; do
    requested_test="$(trim "$requested_test")"
    if [ -n "$requested_test" ]; then
      add_selected_test "$requested_test"
    fi
  done
else
  selected_tests=("${available_tests[@]}")
fi

tests_to_run=()
skipped_tests=()
for test_name in "${selected_tests[@]}"; do
  if is_skipped_test "$test_name"; then
    echo "SKIP $test_name"
    skipped_tests+=("$test_name")
  else
    tests_to_run+=("$test_name")
  fi
done

export SUITE_TESTS="$(join_by_comma "${tests_to_run[@]}")"
export SUITE_SKIPPED_TESTS="$(join_by_comma "${skipped_tests[@]}")"
export SUITE_MAX_WORKERS="$MAX_PARALLEL_TESTS"

if [ "$command" = "cleanup" ]; then
  cleanup_compose_project
  exit 0
fi

rm -rf "$results_dir"
mkdir -p "$results_dir"
: > "$RUNNER_TEMP/compose-test-failures"
trap cleanup_compose_project EXIT

build_arg_flags=()
while IFS= read -r build_arg; do
  build_arg="$(trim "$build_arg")"
  if [ -n "$build_arg" ]; then
    build_arg_flags+=(--build-arg "$build_arg")
  fi
done <<< "$BUILD_ARGS"

cleanup_compose_project

"${compose[@]}" --profile build build \
  "${build_arg_flags[@]}" \
  demo-app-image

"${compose[@]}" build core suite-runner

echo "Selected tests: ${#selected_tests[@]}"
echo "Tests to run: ${#tests_to_run[@]}"

run_compose_test() {
  set -euo pipefail
  local test_name="$1"
  local results_dir="$2"
  shift 2
  local compose=("$@")
  local test_status=0
  trap '"${compose[@]}" stop --timeout 10 "$test_name" || exit 255' EXIT

  "${compose[@]}" start "$test_name" || exit 255
  "${compose[@]}" exec -T suite-runner python run_suite.py --test "$test_name" || test_status=$?
  if [ "$test_status" -gt 1 ] || [ ! -f "$results_dir/$test_name.json" ]; then
    echo "Test runner failed for $test_name" >&2
    exit 255
  fi
  if [ "$container_os" = "linux" ]; then
    "${compose[@]}" exec -T "$test_name" \
      sh -c 'exec cat /sys/fs/cgroup/cpu.stat /sys/fs/cgroup/memory.peak' \
      > "$results_dir/$test_name.metrics" || true
  fi
  exit 0
}
export -f run_compose_test

run_compose_suite() (
  set -euo pipefail
  trap '"${compose[@]}" logs --no-color' EXIT
  "${compose[@]}" up --no-start --no-build suite-runner "${tests_to_run[@]}"

  created_services="$("${compose[@]}" ps --all --services)"
  support_services=()
  while IFS= read -r service; do
    if [ -n "$service" ] && [ ! -f "$action_path/server_tests/$service/test.py" ]; then
      support_services+=("$service")
    fi
  done <<< "$created_services"
  if [ "${#support_services[@]}" -eq 0 ]; then
    echo "No supporting services were created" >&2
    exit 1
  fi
  "${compose[@]}" start --wait --wait-timeout "$STARTUP_TIMEOUT" "${support_services[@]}"

  profile_services=""
  if [ "$container_os" = "linux" ]; then
    profile_services="$(docker ps --all --filter "label=com.docker.compose.project=$COMPOSE_PROJECT_NAME" \
      --filter label=profile=true --format '{{.Label "com.docker.compose.service"}}')"
  fi
  parallel_tests=()
  profiled_tests=()
  for test_name in "${tests_to_run[@]}"; do
    if [ -n "$profile_services" ] && grep -Fxq "$test_name" <<< "$profile_services"; then
      profiled_tests+=("$test_name")
    else
      parallel_tests+=("$test_name")
    fi
  done

  if [ "${#parallel_tests[@]}" -gt 0 ]; then
    printf '%s\0' "${parallel_tests[@]}" |
      xargs -0 -P "$MAX_PARALLEL_TESTS" -I '{}' \
        bash -c 'run_compose_test "$@"' _ '{}' "$results_dir" "${compose[@]}"
  fi

  if [ "${#profiled_tests[@]}" -gt 0 ]; then
    bash "$script_dir/profiling/run.sh" "$(join_by_comma "${profiled_tests[@]}")" "$results_dir" "${compose[@]}"
  fi

  running_services="$("${compose[@]}" ps --status running --services "${support_services[@]}")"
  if [ "$(printf '%s\n' "${support_services[@]}" | sort)" != "$(sort <<< "$running_services")" ]; then
    echo "A supporting service stopped before the suite finished" >&2
    exit 1
  fi
  trap - EXIT
  "${compose[@]}" logs --no-color
  "${compose[@]}" exec -T suite-runner python run_suite.py --summarize
)

set +e
run_compose_suite 2>&1 | tee "$results_dir/app-logs.txt"
suite_status=$?
set -e

if [ "$suite_status" -ne 0 ] && [ ! -f "$results_dir/suite-complete" ]; then
  print_compose_diagnostics
fi

if [ -f "$results_dir/suite-complete" ] && [ "${#tests_to_run[@]}" -gt 0 ]; then
  if grep -Eiq 'Segmentation fault|core dumped|SIGSEGV' "$results_dir/app-logs.txt"; then
    if ! "${compose[@]}" run --rm --no-deps -T suite-runner python run_suite.py --check-app-logs; then
      suite_status=1
    fi
  fi
fi

if [ -f "$results_dir/summary.md" ]; then
  cat "$results_dir/summary.md"
  cp "$results_dir/summary.md" "$RUNNER_TEMP/compose-suite-summary.md"
  if [ -n "${GITHUB_STEP_SUMMARY:-}" ] && [ ! -s "$results_dir/sample-counts.json" ]; then
    cat "$results_dir/summary.md" >> "$GITHUB_STEP_SUMMARY"
  fi
fi
if [ -f "$results_dir/summary.json" ]; then
  cp "$results_dir/summary.json" "$RUNNER_TEMP/compose-suite-summary.json"
fi
if [ -f "$results_dir/failures.txt" ]; then
  cp "$results_dir/failures.txt" "$RUNNER_TEMP/compose-test-failures"
fi

if [ "$suite_status" -ne 0 ] && [ "$IGNORE_FAILURES" = "true" ] && [ -f "$results_dir/suite-complete" ]; then
  echo "Test failures were reported but are being ignored"
  exit 0
fi

exit "$suite_status"
