#!/usr/bin/env bash
set -euo pipefail

here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
IFS=, read -ra tests <<< "$1"
results_dir="$2"
shift 2
compose=("$@")

if ! profiler_id="$(timeout 90 docker run -d --network none --pid host --user 0:0 --cap-drop ALL \
  --cap-add BPF --cap-add PERFMON --cap-add SYS_PTRACE --cap-add CHECKPOINT_RESTORE \
  --cap-add SYS_RESOURCE --cap-add DAC_READ_SEARCH --cap-add SYSLOG \
  -v /sys/kernel/tracing:/sys/kernel/tracing:ro \
  -v "$here/profiling.yaml:/profiling.yaml:ro" \
  otel/opentelemetry-collector-ebpf-profiler:0.167.0@sha256:03ac5a8e7efb99236b110e52327d5c3c43b789f3e67d7505fb7c0c68f15bc7d1 \
  --feature-gates=+service.profilesSupport --config=/profiling.yaml)"; then
  profiler_id=""
  echo "::warning::Could not start CPU profiling"
fi

if [ -n "$profiler_id" ]; then
  trap 'docker rm -f "$profiler_id" >/dev/null || true' EXIT
fi

apps=()
for test_name in "${tests[@]}"; do
  (run_compose_test "$test_name" "$results_dir" "${compose[@]}")
  if [ -n "$profiler_id" ] && app_id="$("${compose[@]}" ps --all --quiet --no-trunc "$test_name")" && [ -n "$app_id" ]; then
    apps+=("$test_name=$app_id")
  fi
done

if [ -n "$profiler_id" ]; then
  # The profiler drops buffered samples on shutdown. Allow one reporting interval plus jitter.
  sleep 3
  docker stop "$profiler_id" >/dev/null || true
  if report="$(mktemp --suffix=.html "$(dirname "$results_dir")/flamegraphs-XXXXXXXX")" &&
    docker cp "$profiler_id:/samples.jsonl" - | tar -xO |
      python3 "$here/flamegraphs.py" "$results_dir" "$report" "${apps[@]}" > "$results_dir/sample-counts.json"; then
    echo "CPU flame graph: $report"
    if [ -n "${GITHUB_OUTPUT:-}" ]; then
      echo "report=$report" >> "$GITHUB_OUTPUT"
    fi
  else
    rm -f "$results_dir/sample-counts.json"
    echo "::warning::Could not collect CPU flame graphs"
  fi
fi
