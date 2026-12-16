from base64 import b64encode
from collections import Counter, defaultdict
import gzip
import json
from pathlib import Path
import sys


def frame(tables, index):
    location = tables["locationTable"][index]
    strings = tables["stringTable"]
    mapping = tables["mappingTable"][location.get("mappingIndex", 0)]
    module = strings[mapping.get("filenameStrindex", 0)]
    for line in location.get("lines", []):
        function = tables["functionTable"][line.get("functionIndex", 0)]
        name = strings[function.get("nameStrindex", 0)]
        if name:
            path = strings[function.get("filenameStrindex", 0)]
            source = f"{path}:{line['line']}" if path and line.get("line") else path
            return name, source
    return module or "[unknown]", ""


def samples(resource):
    for scope in resource.get("scopeProfiles", []):
        for profile in scope.get("profiles", []):
            yield from profile.get("samples", [])


def samples_for_apps(batch, windows_by_app):
    strings = batch["dictionary"]["stringTable"]
    for resource in batch.get("resourceProfiles", []):
        attributes = resource.get("resource", {}).get("attributes", [])
        container = next((
            strings[attr["value"]["stringValueStrindex"]]
            for attr in attributes if strings[attr["keyStrindex"]] == "container.id"
        ), None)
        if container not in windows_by_app:
            continue
        for sample in samples(resource):
            yield sample, windows_by_app[container]


def count_by_workload(timestamps, windows):
    counts = Counter()
    for timestamp in map(int, timestamps):
        for key, start, end in windows:
            if start <= timestamp < end:
                counts[key] += 1
                break
    return counts


def collect(stream, windows_by_app):
    frames = {}
    profiles = defaultdict(Counter)
    for line in stream:
        batch = json.loads(line)
        tables = batch["dictionary"]
        for sample, windows in samples_for_apps(batch, windows_by_app):
            counts = count_by_workload(sample.get("timestampsUnixNano", []), windows)
            if not counts:
                continue
            stack = tables["stackTable"][sample.get("stackIndex", 0)]
            locations = stack.get("locationIndices", [])
            if not locations:
                continue
            path = tuple(frames.setdefault(frame(tables, i), len(frames)) for i in reversed(locations))
            for key, count in counts.items():
                profiles[key][path] += count
    return {
        "frames": list(frames),
        "profiles": {
            key: [[count, path] for path, count in stacks.items()]
            for key, stacks in profiles.items()
        },
    }


def test_windows(results, test, workloads):
    if workloads:
        return [
            (f"{test}/{key}", batch["start"], batch["end"])
            for key, batch in workloads.items() if batch["requests"]
        ]
    result = json.loads((results / f"{test}.json").read_text())
    if result["test_started_ns"] is None:
        return []
    return [(test, result["test_started_ns"], result["test_finished_ns"])]


if __name__ == "__main__":
    results, output = Path(sys.argv[1]), Path(sys.argv[2])
    tests = {}
    windows = {}
    for pair in sys.argv[3:]:
        test, app = pair.split("=", 1)
        batches = results / f"{test}.workloads.json"
        tests[test] = json.loads(batches.read_text()) if batches.exists() else {}
        windows[app] = test_windows(results, test, tests[test])

    report = collect(sys.stdin, windows)
    if not report["profiles"]:
        sys.exit("No CPU samples during test execution")
    report["tests"] = tests
    template = Path(__file__).with_suffix(".html").read_text()
    data = json.dumps(report, separators=(",", ":")).encode()
    payload = b64encode(gzip.compress(data, compresslevel=1)).decode()
    output.write_text(template.replace("PROFILE_DATA", payload))
    totals = Counter()
    for key, stacks in report["profiles"].items():
        test, _, workload = key.partition("/")
        if workload != "warmup":
            totals[test] += sum(count for count, _ in stacks)
    print(json.dumps(totals))
