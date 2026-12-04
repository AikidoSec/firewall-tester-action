from socket import gethostbyname, gethostname

from core_api import CoreApi
from testlib import TestServer, init_server_and_core, with_heartbeats


@with_heartbeats
def run_test(s: TestServer, c: CoreApi, collector, heartbeats):
    response = s.get("/api/pets/", headers={"user": "42", "X-Forwarded-For": "11.22.33.44"})
    collector.soft_assert_response_code_is(response, 200)

    users = heartbeats.wait_for_entries({"42"}, field="users", key="id")
    collector.raise_if_failures()
    user = next(user for user in users if str(user["id"]) == "42")
    actual_ip = (user.get("lastIpAddress") or "").removeprefix("::ffff:")
    expected_ip = gethostbyname(gethostname())
    collector.soft_assert(actual_ip == expected_ip, f"Expected the runner's IP {expected_ip}, got {actual_ip!r}")


if __name__ == "__main__":
    args, s, c = init_server_and_core()
    run_test(s, c)
