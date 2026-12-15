from testlib import *
from core_api import CoreApi


'''
IPv6 addresses in the same /64 share one IP rate limit (1 req / 60 s).
IPv4-mapped IPv6 shares the bucket of the IPv4 address.
'''

CASES = [
    ("2606:2800:220:1::1", "2606:2800:220:1::2", True,
     "same /64 (different interface id)"),
    ("2606:2800:220:2::1", "2606:2800:220:3::1", False,
     "different /64"),
    ("2606:2800:220:4::1", "2606:2800:0220:0004:abcd:0:0:2", True,
     "same /64 (different text format)"),
    ("93.184.216.10", "93.184.216.11", False,
     "different IPv4 addresses"),
    ("::ffff:93.184.216.20", "93.184.216.20", True,
     "IPv4-mapped IPv6 shares bucket with IPv4"),
    ("::ffff:93.184.216.30", "::ffff:93.184.216.31", False,
     "different IPv4-mapped IPv6 addresses"),
]


def run_test(s: TestServer, c: CoreApi):
    collector = AssertionCollector()

    for first_ip, second_ip, share_bucket, description in CASES:
        first = s.get("/test_ratelimiting_1",
                      headers={"X-Forwarded-For": first_ip})
        collector.soft_assert_response_code_is(
            first, 200, f"[{description}] first request from {first_ip} should succeed")

        second = s.get("/test_ratelimiting_1",
                       headers={"X-Forwarded-For": second_ip})
        collector.soft_assert_response_code_is(
            second, 429 if share_bucket else 200,
            f"[{description}] request from {second_ip} after {first_ip} should be "
            f"{'rate limited' if share_bucket else 'allowed'}")

    collector.raise_if_failures()


if __name__ == "__main__":
    args, s, c = init_server_and_core()
    run_test(s, c)
