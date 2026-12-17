import json

from testlib import *
from core_api import CoreApi


def run_test(s: TestServer, c: CoreApi, cs: TestControlServer):
    cs.check_health()
    health = localhost_get_request(
        cs.port, "/health", host=TEST_CONTROL_SERVER_HOST).json()
    if health["service"] != "apache-mod-php-control-server":
        return

    cs.start_server()
    assert_response_code_is(s.get("/api/pets/"), 200)

    cs.graceful_restart()
    cs.status_is_running(True)
    assert_response_code_is(s.get("/api/pets/"), 200)

    logs = json.loads(cs.get_server_logs(lines=10000))["logs"]["apache_error"]
    assert logs != "Log not found"
    assert "AH00052" not in logs, logs[-2000:]


if __name__ == "__main__":
    args, s, c, cs = init_server_and_core()
    run_test(s, c, cs)
