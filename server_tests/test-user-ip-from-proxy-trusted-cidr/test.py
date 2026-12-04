from socket import gethostbyname, gethostname

from core_api import CoreApi
from testlib import TestServer, init_server_and_core, with_heartbeats


@with_heartbeats
def run_test(s: TestServer, c: CoreApi, collector, heartbeats):
    runner_ip = gethostbyname(gethostname())
    cases = [
        ("42", "11.22.33.44, 2.16.53.5, 185.245.252.7, 185.245.252.8", "2.16.53.5"),
        ("43", "185.245.252.7", runner_ip),
    ]
    for user_id, forwarded_for, _ in cases:
        response = s.get("/api/pets/", headers={"user": user_id, "X-Forwarded-For": forwarded_for})
        collector.soft_assert_response_code_is(response, 200, f"X-Forwarded-For={forwarded_for!r}")

    user_ids = {user_id for user_id, _, _ in cases}
    users = heartbeats.wait_for_entries(user_ids, field="users", key="id")
    collector.raise_if_failures()
    reported_ips = {str(user["id"]): user.get("lastIpAddress") for user in users}
    for user_id, forwarded_for, expected_ip in cases:
        actual_ip = (reported_ips[user_id] or "").removeprefix("::ffff:")
        collector.soft_assert(
            actual_ip == expected_ip, f"X-Forwarded-For={forwarded_for!r}: expected {expected_ip}, got {actual_ip!r}"
        )


if __name__ == "__main__":
    args, s, c = init_server_and_core()
    run_test(s, c)
