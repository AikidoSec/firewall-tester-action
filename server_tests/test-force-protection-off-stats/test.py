from testlib import *
from core_api import CoreApi

"""
Routes with forceProtectionOff are counted and discovered, but attacks are not blocked or reported

This test verifies that:
1. Requests to routes with protection disabled are not blocked, even when they contain attacks
2. Requests to routes with protection disabled are still counted in `stats.requests.total`
3. Routes with protection disabled are still discovered (routes in heartbeat)
4. Requests to routes with protection disabled do not count towards attack statistics
"""


@with_heartbeats
def run_test(s: TestServer, c: CoreApi, collector, heartbeats):
    for _ in range(3):
        response = s.post("/api/create", {"name": "test2", "age": 34})
        collector.soft_assert_response_code_is(
            response, 200, "POST /api/create (protection off)"
        )
    response = s.post(
        "/api/create", {"name": "Malicious Pet', 'Gru from the Minions') --"}
    )
    collector.soft_assert_response_code_is(
        response, 200, "sql injection on route with protection off"
    )
    response = s.get("/api/read?path=../secrets/key.txt")
    collector.soft_assert_response_code_is(
        response, 200, "path traversal on route with protection off"
    )

    response = s.get("/api/pets/")
    collector.soft_assert_response_code_is(response, 200, "GET /api/pets")

    heartbeats.wait_for_counts("requests", "total", 6, since_startup=True)
    discovered = {route["path"] for route in heartbeats.entries("routes", since_startup=True)}
    for path in ("/api/create", "/api/read"):
        collector.soft_assert(
            path in discovered,
            f"Route with protection off {path} should still be discovered, found {sorted(discovered)}",
        )

    attacks = heartbeats.attacks_detected()
    collector.soft_assert(attacks == 0, f"Attacks detected should be 0, found {attacks}")


if __name__ == "__main__":
    _, s, c = init_server_and_core()
    run_test(s, c)
