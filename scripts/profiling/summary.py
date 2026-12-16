from collections import Counter
import json
import os
from pathlib import Path


def add_links(summary, results, url):
    samples = json.loads((results / "sample-counts.json").read_text())
    totals = Counter()
    for key, count in samples.items():
        if not key.endswith("/warmup"):
            totals[key.split("/")[0]] += count

    table, separator, failures = summary.partition("\n<details>")
    lines = table.splitlines()
    for i, line in enumerate(lines):
        if line.startswith("- **Failed:**"):
            lines[i] += f"\n- [CPU flame graph]({url})"
            continue

        row = line.split("|", 5)
        if len(row) != 6:
            continue
        test, cpu = row[1].strip(), row[4].strip()
        if test in totals:
            label = cpu if cpu != "N/A" else "Flame graph"
            row[4] = f' [{label}]({url}#{test} "CPU flame graph ({totals[test]} samples)") '
            lines[i] = "|".join(row)

    return "\n".join(lines) + "\n" + separator + failures


temp = Path(os.environ["RUNNER_TEMP"])
summary = (temp / "compose-suite-summary.md").read_text()
if url := os.environ["REPORT_URL"]:
    summary = add_links(summary, temp / "compose-suite-results", url)
with open(os.environ["GITHUB_STEP_SUMMARY"], "a") as output:
    output.write(summary)
