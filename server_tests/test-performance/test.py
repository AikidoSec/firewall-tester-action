import json
import os
from pathlib import Path
import time

import requests

from testlib import TEST_SERVER_HOST, init_server_and_core


WARMUP = 20
REQUESTS = 400


def run_test(port):
    batches = {}
    base = f"http://{TEST_SERVER_HOST}:{port}"

    with requests.Session() as session:
        session.trust_env = False

        def measure(key, label, route, expected=200, **kwargs):
            method = "POST" if "json" in kwargs or "data" in kwargs else "GET"
            request = requests.Request(method, base + route, **kwargs).prepare()
            batch = {"label": label, "route": f"{method} {route}", "requests": 0}
            batches[key] = batch
            for i in range(WARMUP + REQUESTS):
                if i == WARMUP:
                    start = time.time_ns()
                try:
                    response = session.send(request, timeout=10, allow_redirects=False)
                except requests.RequestException as error:
                    batch["status"] = f"Skipped ({type(error).__name__})"
                    print(label, batch["status"])
                    return
                if response.status_code != expected:
                    batch["status"] = f"Skipped (HTTP {response.status_code}, expected {expected})"
                    print(label, batch["status"])
                    return
            batch.update(start=start, end=time.time_ns(), requests=REQUESTS, status=str(expected))
            print(label, REQUESTS, "requests", expected)

        measure("simple", "Simple GET", "/test_ratelimiting_2")
        measure("headers", "Query, cookies and user headers", "/test_ratelimiting_2",
                params={"search": "blue collar", "page": 2, "tag": ["pets", "dogs"]},
                headers={"user": "123456", "X-Forwarded-For": "203.0.113.42",
                         "Cookie": "locale=en; theme=dark; cart=1234"})
        measure("rate-limit", "Rate limit check", "/test_ratelimiting_1")
        measure("missing", "Missing route", "/not-found", expected=404)
        measure("bot", "Blocked bot", "/api/pets/", expected=403,
                headers={"User-Agent": "BlockedTestBot"})
        measure("user", "Blocked user", "/api/pets/", expected=403, headers={"user": "789"})
        measure("file", "File read", "/api/read?path=home.txt")
        measure("outbound", "Local HTTP request", "/api/request", json={"url": "http://core:3000/health"})

        # Read before inserting pets so the response size stays constant.
        measure("database", "Database read", "/api/pets/")
        measure("json", "Small JSON write", "/api/create", json={"name": "Luna"})
        measure("nested", "Nested JSON write", "/api/create", json={
            "name": "Otis",
            "owner": {"address": {"city": "Berlin", "country": "DE"}},
            "items": [{"id": i, "options": {"size": "M", "colors": ["red", "blue"]}} for i in range(32)],
        })
        measure("large", "JSON write with 64 KiB of text", "/api/create",
                json={"name": "Coco", "description": "blue sky" * 8192})
        measure("form", "URL-encoded form", "/api/create-form", data={"name": "Milo", "age": 4})
        measure("multipart", "Multipart upload", "/api/create-form", data={"name": "Rex"},
                files={"file": ("notes.txt", b"pet care\n" * 1024, "text/plain")})

    path = Path(os.environ["SUITE_RESULTS_DIR"]) / f"{TEST_SERVER_HOST}.workloads.json"
    path.write_text(json.dumps(batches), encoding="utf-8")
    if not any(batch["requests"] for batch in batches.values()):
        raise RuntimeError("No performance workload completed")


if __name__ == "__main__":
    args, _, _ = init_server_and_core()
    run_test(args.server_port)
