import json
import os
from pathlib import Path
import time

import requests

from testlib import TEST_SERVER_HOST, init_server_and_core


WARMUP_SECONDS = 20
WARMUP_BATCH = 20
REQUESTS = 400


def send_batch(session, request, expected, count):
    for i in range(count):
        try:
            response = session.send(request, timeout=10, allow_redirects=False)
        except requests.RequestException as error:
            return i + 1, type(error).__name__
        if response.status_code != expected:
            return i + 1, f"HTTP {response.status_code}, expected {expected}"
    return count, None


def prepare_workloads(base):
    workloads = {}

    def prepare(key, label, route, expected=200, **kwargs):
        method = "POST" if "json" in kwargs or "data" in kwargs else "GET"
        request = requests.Request(method, base + route, **kwargs).prepare()
        result = {"label": label, "route": f"{method} {route}", "requests": 0}
        workloads[key] = (request, expected, result)

    prepare("simple", "Simple GET", "/test_ratelimiting_2")
    prepare("headers", "Query, cookies and user headers", "/test_ratelimiting_2",
            params={"search": "blue collar", "page": 2, "tag": ["pets", "dogs"]},
            headers={"user": "123456", "X-Forwarded-For": "203.0.113.42",
                     "Cookie": "locale=en; theme=dark; cart=1234"})
    prepare("rate-limit", "Rate limit check", "/test_ratelimiting_1")
    prepare("missing", "Missing route", "/not-found", expected=404)
    prepare("bot", "Blocked bot", "/api/pets/", expected=403,
            headers={"User-Agent": "BlockedTestBot"})
    prepare("user", "Blocked user", "/api/pets/", expected=403, headers={"user": "789"})
    prepare("file", "File read", "/api/read?path=home.txt")
    prepare("outbound", "Local HTTP request", "/api/request", json={"url": "http://core:3000/health"})

    # Read before inserting pets so the response size stays constant.
    prepare("database", "Database read", "/api/pets/")
    prepare("json", "Small JSON write", "/api/create", json={"name": "Luna"})
    prepare("nested", "Nested JSON write", "/api/create", json={
        "name": "Otis",
        "owner": {"address": {"city": "Berlin", "country": "DE"}},
        "items": [{"id": i, "options": {"size": "M", "colors": ["red", "blue"]}} for i in range(32)],
    })
    prepare("large", "JSON write with 64 KiB of text", "/api/create",
            json={"name": "Coco", "description": "blue sky" * 8192})
    prepare("form", "URL-encoded form", "/api/create-form", data={"name": "Milo", "age": 4})
    prepare("multipart", "Multipart upload", "/api/create-form", data={"name": "Rex"},
            files={"file": ("notes.txt", b"pet care\n" * 1024, "text/plain")})
    return workloads


def run_round(session, workloads, count, *, measure=False):
    sent = 0
    for request, expected, result in workloads.values():
        if "status" in result:
            continue
        start = time.time_ns()
        attempts, error = send_batch(session, request, expected, count)
        sent += attempts
        if error:
            result["status"] = f"Skipped ({error})"
            print(result["label"], result["status"])
        elif measure:
            result.update(start=start, end=time.time_ns(), requests=count, status=str(expected))
            print(result["label"], count, "requests", expected)
    return sent


def run_test(port):
    base = f"http://{TEST_SERVER_HOST}:{port}"
    workloads = prepare_workloads(base)
    with requests.Session() as session:
        session.trust_env = False
        warmup = {"label": "Warmup", "start": time.time_ns(), "requests": 0}
        deadline = time.monotonic() + WARMUP_SECONDS
        while time.monotonic() < deadline:
            sent = run_round(session, workloads, WARMUP_BATCH)
            if not sent:
                break
            warmup["requests"] += sent
            session.get(base + "/clear", timeout=10).raise_for_status()
        warmup["end"] = time.time_ns()
        run_round(session, workloads, REQUESTS, measure=True)

    batches = {key: result for key, (_, _, result) in workloads.items()}
    path = Path(os.environ["SUITE_RESULTS_DIR"]) / f"{TEST_SERVER_HOST}.workloads.json"
    path.write_text(json.dumps({"warmup": warmup, **batches}), encoding="utf-8")
    if not any(batch["requests"] for batch in batches.values()):
        raise RuntimeError("No performance workload completed")


if __name__ == "__main__":
    args, _, _ = init_server_and_core()
    run_test(args.server_port)
