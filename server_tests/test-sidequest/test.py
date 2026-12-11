from concurrent.futures import ThreadPoolExecutor
import time
from urllib.parse import urlencode

import requests

from core_api import CoreApi
from testlib import TestServer, assert_response_code_is, init_server_and_core, with_heartbeats


IP = "1.1.1.1"
BYPASSED_IP = "8.8.8.8"
UNLISTED_IP = "9.9.9.9"
BLOCKED_IP = "208.67.222.222"
CLIENT = {"X-Forwarded-For": IP}
FORM = {**CLIENT, "Content-Type": "application/x-www-form-urlencoded"}
DECOY_PATH = "/test%2Fdecoy"
DEMO_PATH = "/test_ratelimiting_1"
FORM_PATH = "/api/create-form"
TIMEOUT_PATH = "/api/create"
FIXTURE_PATH = "/api/runtime/sidequest/fixture"
DECOY_BODY = "test decoy"


def mock_request(c, method, path=FIXTURE_PATH, **kwargs):
    return requests.request(
        method, f"{c.core_url}{path}",
        headers={"Authorization": c.token}, timeout=5, **kwargs,
    )


def traffic(c):
    response = mock_request(c, "GET")
    response.raise_for_status()
    return response.json()


def wait_until(check, message, timeout, interval=0.02):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if check():
            return
        time.sleep(interval)
    raise AssertionError(message)


def gets_decoy(s, ip):
    response = s.get(DEMO_PATH, headers={"X-Forwarded-For": ip}, timeout=5)
    assert_response_code_is(response, 200, f"GET {DEMO_PATH} from {ip}")
    return response.text == DECOY_BODY


def wait_for_sidequest(s, c):
    requests_sent = 0

    def ready():
        nonlocal requests_sent
        response = s.request("GET", "/api/pets/", data=None, headers=CLIENT, timeout=10)
        assert_response_code_is(response, 200, "A lookup miss should reach the app")
        requests_sent += 1
        return bool(traffic(c)["lookups"])

    wait_until(ready, "Agent did not apply the startup Sidequest config", timeout=10)
    return requests_sent


def check_decoys(s, c):
    before = len(traffic(c)["lookups"])
    for method in ("GET", "HEAD"):
        response = s.get_raw(f"{DECOY_PATH}?source=test", headers=CLIENT, method=method, timeout=5)
        assert_response_code_is(response, 200, f"{method} decoy")
        assert response.headers.get("Cache-Control") == "no-store", response.headers
        expected_body = DECOY_BODY.encode() if method == "GET" else b""
        assert response.content == expected_body, f"Unexpected {method} decoy body: {response.content!r}"

    lookups = traffic(c)["lookups"][before:]
    assert lookups == [
        {"ipAddress": IP, "method": method, "path": DECOY_PATH}
        for method in ("GET", "HEAD")
    ], lookups

    before = len(traffic(c)["lookups"])
    for ip, label in ((UNLISTED_IP, "unlisted IP"), (BYPASSED_IP, "bypassed IP")):
        assert not gets_decoy(s, ip), f"Sidequest served a decoy to a {label}"
    blocked = s.get(DEMO_PATH, headers={"X-Forwarded-For": BLOCKED_IP}, timeout=5)
    assert_response_code_is(blocked, 403, "Zen should block a Sidequest-eligible IP")
    response = s.get("/test_ratelimiting_2", headers=CLIENT, timeout=5)
    assert_response_code_is(response, 200, "Protection is forced off on this route")
    assert len(traffic(c)["lookups"]) == before, "Sidequest looked up a request it should skip"


def check_forms(s, c):
    def submit(challenge, name, answer="42"):
        return s.post_raw(
            FORM_PATH, urlencode({"challenge": challenge, "name": name, "answer": answer}),
            headers=FORM, timeout=5,
        )

    before = traffic(c)
    response = submit("test-challenge", "Decoy Pet")
    assert_response_code_is(response, 200, "Valid Sidequest form")
    assert response.text == "test continuation response", response.text
    after = traffic(c)
    lookups = after["lookups"][len(before["lookups"]):]
    assert lookups == [{"ipAddress": IP, "method": "POST", "path": FORM_PATH}], lookups
    submissions = after["submissions"][len(before["submissions"]):]
    assert submissions == [{
        "ipAddress": IP,
        "continuationId": "test-continuation",
        "bodyFields": {"answer": "42", "challenge": "test-challenge"},
    }], submissions

    response = submit("test-challenge", "Oversized Form Pet", answer="x" * 128)
    assert_response_code_is(response, 200, "Oversized form should reach the app")
    assert traffic(c)["submissions"] == after["submissions"], "Sidequest submitted an invalid form"

    fallthroughs = (
        ("wrong", "42", "Wrong Challenge Pet", "Invalid challenge rejected by /submit"),
        ("test-challenge", "wrong answer", "Submission Miss Pet", "204 from /submit"),
        ("test-challenge", "slow", "Submission Timeout Pet", "Total deadline exceeded by /response and /submit"),
    )
    for challenge, answer, name, label in fallthroughs:
        response = submit(challenge, name, answer)
        assert_response_code_is(response, 200, label)
        assert response.text not in ("test continuation response", "late decoy"), label

    submissions = traffic(c)["submissions"][len(after["submissions"]):]
    assert submissions == [
        {"ipAddress": IP, "continuationId": "test-continuation",
         "bodyFields": {"answer": answer, "challenge": challenge}}
        for challenge, answer, _, _ in fallthroughs
    ], submissions


def check_inflight_limit(s, c):
    before = traffic(c)

    def timeout_lookup_started():
        return any(
            lookup["path"] == TIMEOUT_PATH
            for lookup in traffic(c)["lookups"][len(before["lookups"]):]
        )

    with ThreadPoolExecutor(max_workers=1) as executor:
        pending = executor.submit(
            s.post, TIMEOUT_PATH, {"name": "Timeout Pet", "age": 34}, headers=CLIENT, timeout=5,
        )
        wait_until(timeout_lookup_started, "The lookup that should time out did not start", timeout=2)
        assert not gets_decoy(s, IP), "Sidequest returned a decoy while at capacity"
        assert_response_code_is(pending.result(), 200, "Lookup timeout should reach the app")

    after = traffic(c)
    lookups = after["lookups"][len(before["lookups"]):]
    assert lookups == [{"ipAddress": IP, "method": "POST", "path": TIMEOUT_PATH}], lookups
    assert after["submissions"] == before["submissions"], "Timed-out lookup submitted a form"

    assert gets_decoy(s, IP), "Sidequest did not serve a decoy after a slot became free"


def check_live_config(s, c):
    config = traffic(c)["config"]
    updated_at = config["updatedAt"]

    def send_ip_update(added, removed, timestamp):
        def deliver():
            response = mock_request(c, "POST", f"{FIXTURE_PATH}/ips-changed", json={
                "added": added, "removed": removed, "updatedAt": timestamp,
            })
            if response.status_code == 409:
                return False
            assert_response_code_is(response, 204, "Publish Sidequest IP update")
            return True

        wait_until(deliver, "Agent did not connect to the realtime stream", timeout=5)

    send_ip_update([UNLISTED_IP], [], updated_at + 1)
    wait_until(lambda: gets_decoy(s, UNLISTED_IP), "SSE did not add the new IP", timeout=5)

    send_ip_update([], [UNLISTED_IP], updated_at)
    send_ip_update([], [IP], updated_at + 2)
    wait_until(lambda: not gets_decoy(s, IP), "SSE did not remove the original IP", timeout=5)
    assert gets_decoy(s, UNLISTED_IP), "Agent applied a stale SSE removal"

    response = mock_request(c, "PATCH", json={
        **config, "sidequestIPs": [IP], "updatedAt": updated_at + 3,
    })
    assert_response_code_is(response, 204, "Stage a Sidequest snapshot without sending an SSE event")
    wait_until(lambda: gets_decoy(s, IP), "Sidequest config poll did not restore the original IP",
               timeout=75, interval=1)
    assert not gets_decoy(s, UNLISTED_IP), "Config poll merged the snapshot instead of replacing the IP list"


@with_heartbeats
def run_test(s: TestServer, c: CoreApi, collector, heartbeats):
    readiness_requests = wait_for_sidequest(s, c)
    check_decoys(s, c)
    check_forms(s, c)
    check_inflight_limit(s, c)

    response = s.get("/api/pets/", timeout=5)
    assert_response_code_is(response, 200)
    names = {pet["name"] for pet in response.json()}
    expected = {"Wrong Challenge Pet", "Oversized Form Pet", "Submission Miss Pet",
                "Submission Timeout Pet", "Timeout Pet"}
    assert expected <= names, f"App did not receive the fallthrough bodies: {expected - names}"
    assert "Decoy Pet" not in names, "App handled the form after Sidequest served a decoy"

    # Count the app responses, including the runner's startup request, but not decoys or bypasses.
    heartbeats.wait_for_counts("requests", "total", 10 + readiness_requests, since_startup=True)
    routes = {route["path"] for route in heartbeats.entries("routes", since_startup=True)}
    collector.soft_assert("/api/create" in routes, f"Missing fallthrough route in heartbeat: {routes}")
    collector.soft_assert(
        not routes.intersection({DECOY_PATH, "/test/decoy"}),
        f"Decoy route was reported in heartbeat: {routes}",
    )
    collector.raise_if_failures()
    check_live_config(s, c)


if __name__ == "__main__":
    _, s, c = init_server_and_core()
    run_test(s, c)
