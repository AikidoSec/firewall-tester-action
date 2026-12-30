import time

import requests

from core_api import CoreApi
from testlib import TestServer, assert_response_body_contains, assert_response_code_is, init_server_and_core


IP = "1.1.1.1"
BYPASSED_IP = "8.8.8.8"
UNLISTED_IP = "9.9.9.9"
BLOCKED_IP = "208.67.222.222"
CLIENT = {"X-Forwarded-For": IP}
DEMO_PATH = "/test_ratelimiting_1"
FIXTURE_PATH = "/api/runtime/sidequest/fixture"
SIDEQUEST_REASON = "suspicious activity"


def mock_request(c, method, path=FIXTURE_PATH, **kwargs):
    return requests.request(
        method, f"{c.core_url}{path}",
        headers={"Authorization": c.token}, timeout=5, **kwargs,
    )


def fixture(c):
    response = mock_request(c, "GET")
    response.raise_for_status()
    return response.json()


def wait_until(check, message, timeout, interval=0.1):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if check():
            return
        time.sleep(interval)
    raise AssertionError(message)


def is_blocked(s, ip, path=DEMO_PATH):
    response = s.request("GET", path, data=None, headers={"X-Forwarded-For": ip}, timeout=5)
    if response.status_code == 200:
        return False
    assert_response_code_is(response, 403, f"GET {path} from {ip}")
    assert_response_body_contains(response, SIDEQUEST_REASON, f"Expected a Sidequest block for {ip}")
    return True


def check_blocking(s):
    wait_until(lambda: is_blocked(s, IP), "Agent did not apply the startup Sidequest config", timeout=10)
    assert not is_blocked(s, UNLISTED_IP), "Sidequest blocked an unlisted IP"
    assert not is_blocked(s, BYPASSED_IP), "Sidequest blocked a bypassed IP"
    assert is_blocked(s, IP, "/test_ratelimiting_2"), "forceProtectionOff should not disable IP blocking"

    response = s.get(DEMO_PATH, headers={"X-Forwarded-For": BLOCKED_IP}, timeout=5)
    assert_response_code_is(response, 403, "IP on both the firewall and Sidequest lists")
    assert SIDEQUEST_REASON not in response.text, "The firewall block should take precedence over Sidequest"

    response = s.get_raw(DEMO_PATH, method="HEAD", headers=CLIENT, timeout=5)
    assert_response_code_is(response, 403, "HEAD from a Sidequest IP")

    response = s.post("/api/create", {"name": "Blocked Pet", "age": 34}, headers=CLIENT, timeout=5)
    assert_response_code_is(response, 403, "POST from a Sidequest IP")
    assert_response_body_contains(response, SIDEQUEST_REASON)
    response = s.get("/api/pets/", timeout=5)
    assert_response_code_is(response, 200)
    assert all(pet["name"] != "Blocked Pet" for pet in response.json()), "App handled the blocked POST"


def check_live_config(s, c):
    config = fixture(c)["config"]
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
    wait_until(lambda: is_blocked(s, UNLISTED_IP), "SSE did not add the new IP", timeout=5)
    assert is_blocked(s, IP), "SSE addition replaced the existing IP list"

    send_ip_update([], [UNLISTED_IP], updated_at)
    send_ip_update([], [IP], updated_at + 2)
    wait_until(lambda: not is_blocked(s, IP), "SSE did not remove the original IP", timeout=5)
    assert is_blocked(s, UNLISTED_IP), "Agent applied a stale SSE removal"

    response = mock_request(c, "PATCH", json={
        **config, "sidequestIPs": [IP], "updatedAt": updated_at + 3,
    })
    assert_response_code_is(response, 204, "Stage a Sidequest snapshot without sending an SSE event")
    wait_until(lambda: is_blocked(s, IP), "Sidequest config poll did not restore the original IP",
               timeout=75, interval=1)
    assert not is_blocked(s, UNLISTED_IP), "Config poll merged the snapshot instead of replacing the IP list"


def run_test(s: TestServer, c: CoreApi):
    check_blocking(s)
    check_live_config(s, c)
    requests_sent = fixture(c)["decoyRequests"]
    assert not requests_sent, f"Agent called retired Sidequest endpoints: {requests_sent}"


if __name__ == "__main__":
    _, s, c = init_server_and_core()
    run_test(s, c)
