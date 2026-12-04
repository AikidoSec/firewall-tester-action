from core_api import CoreApi
from testlib import AssertionCollector, TestServer, init_server_and_core


def run_test(s: TestServer, c: CoreApi):
    collector = AssertionCollector()
    for client_ip in ("2.16.53.5", "fe80::1%eth0", "fe80::1%wlan0", "fe80::2", "fe80::2%wlan0"):
        forwarded_for = f"11.22.33.44, 11.22.33.45, {client_ip}, 185.245.252.7"
        response = s.get("/api/pets/", headers={"X-Forwarded-For": forwarded_for})
        collector.soft_assert_response_code_is(response, 200, f"Allowlisted second hop {client_ip}")
        if response.status_code == 200:
            collector.soft_assert(isinstance(response.json(), list), f"Expected a list for {client_ip}")

    for forwarded_for in ("fe80::1, fe80::3, fe80::2", "2.16.53.5", "2.16.53.5, invalid, 2.16.53.5"):
        response = s.get("/api/pets/", headers={"X-Forwarded-For": forwarded_for})
        collector.soft_assert_response_code_is(response, 403, f"X-Forwarded-For={forwarded_for!r}")
        collector.soft_assert_response_body_contains(response, "not allowed")

    collector.raise_if_failures()


if __name__ == "__main__":
    _, s, c = init_server_and_core()
    run_test(s, c)
