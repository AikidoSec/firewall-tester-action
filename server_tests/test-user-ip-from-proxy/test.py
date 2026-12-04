from socket import gethostname, gethostbyname
from testlib import *
from core_api import CoreApi

'''
Tests that when AIKIDO_TRUST_PROXY=true and AIKIDO_CLIENT_IP_HEADER=X-Real-IP,
the user's lastIpAddress in heartbeat events reflects the resolved client IP
from the proxy header — not the raw TCP connection IP (e.g. Docker bridge).

1. Send requests with a user header and X-Real-IP proxy header.
2. Wait for a heartbeat event.
3. Verify the user's lastIpAddress matches X-Real-IP, not the container IP.
4. Verify a request without X-Real-IP reports the runner's container IP.
   The runner and app are separate containers, so the runner is the client.
'''

@with_heartbeats
def run_test(s: TestServer, c: CoreApi, collector, heartbeats):
    runner_ip = gethostbyname(gethostname())
    cases = [
        ("42", "11.22.33.44", "11.22.33.44"),
        ("43", None, runner_ip),
        ("44", "11.22.33.44, 2.16.53.5, 10.0.0.5", "2.16.53.5"),
    ]
    for user_id, proxy_header, _ in cases:
        headers = {"user": user_id}
        if proxy_header is not None:
            headers["X-Real-IP"] = proxy_header
        response = s.get("/api/pets/", headers=headers)
        collector.soft_assert_response_code_is(response, 200, f"User {user_id}, X-Real-IP={proxy_header!r}")

    user_ids = {user_id for user_id, _, _ in cases}
    users = heartbeats.wait_for_entries(user_ids, field="users", key="id")
    collector.raise_if_failures()
    reported_ips = {str(user["id"]): user.get("lastIpAddress") for user in users}
    for user_id, proxy_header, expected_ip in cases:
        actual_ip = reported_ips[user_id]
        if proxy_header is None and actual_ip:
            actual_ip = actual_ip.removeprefix("::ffff:")
        collector.soft_assert(
            actual_ip == expected_ip,
            f"User {user_id}, X-Real-IP={proxy_header!r}: expected {expected_ip}, got {actual_ip!r}",
        )


if __name__ == "__main__":
    args, s, c = init_server_and_core()
    run_test(s, c)
