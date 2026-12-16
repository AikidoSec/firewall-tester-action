from html import escape
import json
import os
from pathlib import Path
import re
import socket
import subprocess
import sys
import time
import traceback

import psycopg
from psycopg import sql
import requests

from core_api import CoreApi
from testlib import AssertionCollector, format_test_failure


IS_WINDOWS = os.name == "nt"
WORKSPACE = Path(os.environ.get("WORKSPACE_ROOT", r"C:\workspace" if IS_WINDOWS else "/workspace"))
SERVER_TESTS = WORKSPACE / "server_tests"
RESULTS = Path(os.environ.get("SUITE_RESULTS_DIR", r"C:\results" if IS_WINDOWS else "/results"))
SETUP_COMPLETE = RESULTS / "setup-complete"
SUITE_COMPLETE = RESULTS / "suite-complete"
TEST_TIMEOUT_SECONDS = 15 * 60
TESTS_WITHOUT_STARTUP_CONFIG = {
    "test-aikido-disable",
    "test-internet-not-available",
    "test-invalid-token",
    "test-no-token-set",
}
TEST_NAME_PATTERN = re.compile(r"^(?:test|control-test)-[a-z0-9][a-z0-9-]*$")


def csv_values(name: str) -> list[str]:
    return [value.strip() for value in os.environ.get(name, "").split(",") if value.strip()]


def token_for(test_name: str) -> str:
    return f"AIK_RUNTIME_1_{test_name}"


def control_server_port() -> str:
    return os.environ.get("CONTROL_SERVER_PORT") or "8081"


def connect_to_database() -> psycopg.Connection:
    return psycopg.connect(
        host=os.environ["POSTGRES_HOST"],
        port=os.environ.get("POSTGRES_PORT", "5432"),
        user=os.environ["POSTGRES_ADMIN_USER"],
        password=os.environ["POSTGRES_ADMIN_PASSWORD"],
        dbname="postgres",
        autocommit=True,
    )


def prepare_database_role(connection: psycopg.Connection) -> None:
    database_user = os.environ["POSTGRES_USER"]
    database_password = os.environ["POSTGRES_PASSWORD"]

    with connection.cursor() as cursor:
        cursor.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (database_user,))
        role_exists = cursor.fetchone() is not None
        role_statement = sql.SQL(
            "ALTER ROLE {} WITH LOGIN PASSWORD {}"
            if role_exists
            else "CREATE ROLE {} WITH LOGIN PASSWORD {}"
        ).format(sql.Identifier(database_user), sql.Literal(database_password))
        cursor.execute(role_statement)


def prepare_database(connection: psycopg.Connection, test_name: str) -> None:
    database_user = os.environ["POSTGRES_USER"]
    with connection.cursor() as cursor:
        cursor.execute("SELECT 1 FROM pg_database WHERE datname = %s", (test_name,))
        if cursor.fetchone() is None:
            cursor.execute(
                sql.SQL("CREATE DATABASE {} OWNER {}").format(
                    sql.Identifier(test_name), sql.Identifier(database_user)
                )
            )


def request_core(method: str, path: str, **kwargs) -> requests.Response:
    deadline = time.monotonic() + 60
    last_error = None

    with requests.Session() as session:
        session.trust_env = False
        for attempt in range(10):
            try:
                remaining_seconds = deadline - time.monotonic()
                if remaining_seconds <= 0:
                    break
                response = session.request(
                    method,
                    f"{os.environ['CORE_URL']}{path}",
                    timeout=min(10, remaining_seconds),
                    **kwargs,
                )
                response.raise_for_status()
                return response
            except requests.RequestException as error:
                last_error = error
                if attempt < 9:
                    time.sleep(min(2, max(0, deadline - time.monotonic())))

    raise RuntimeError(f"Core setup request failed: {last_error}")


def run_setup(test_name: str, database: psycopg.Connection) -> None:
    if not TEST_NAME_PATTERN.fullmatch(test_name):
        raise RuntimeError(f"Invalid test name: {test_name}")
    test_dir = SERVER_TESTS / test_name
    if not (test_dir / "test.py").is_file():
        raise RuntimeError(f"Unknown test: {test_name}")

    print(f"SETUP {test_name}", flush=True)
    print(f"Preparing database for {test_name}", flush=True)
    prepare_database(database, test_name)

    token = token_for(test_name)
    headers = {"Authorization": token}
    print("Registering core app token", flush=True)
    request_core("POST", "/api/runtime/apps", json={"token": token})

    config_path = test_dir / "start_config.json"
    if config_path.is_file():
        print("Uploading runtime config", flush=True)
        request_core(
            "POST",
            "/api/runtime/config",
            headers=headers,
            json=json.loads(config_path.read_text(encoding="utf-8")),
        )

    firewall_path = test_dir / "start_firewall.json"
    if firewall_path.is_file():
        print("Uploading firewall lists", flush=True)
        request_core(
            "POST",
            "/api/runtime/firewall/lists",
            headers=headers,
            json=json.loads(firewall_path.read_text(encoding="utf-8")),
        )

    sidequest_path = test_dir / "start_sidequest.json"
    if sidequest_path.is_file():
        print("Uploading Sidequest fixture", flush=True)
        request_core(
            "POST",
            "/api/runtime/sidequest/fixture",
            headers=headers,
            json=json.loads(sidequest_path.read_text(encoding="utf-8")),
        )

    print("Validating core app token", flush=True)
    request_core("GET", "/api/runtime/events", headers=headers)
    print(f"Setup completed for {test_name}", flush=True)


def wait_for_app(test_name: str, app_host: str, output, deadline: float) -> None:
    is_control_test = test_name.startswith("control-test-")
    port = int(
        control_server_port()
        if is_control_test
        else os.environ.get("APP_PORT", "8080")
    )
    last_error = None

    while time.monotonic() < deadline:
        try:
            with socket.create_connection((app_host, port), timeout=2):
                break
        except OSError as error:
            last_error = error
            print(
                f"Waiting for {'control server' if is_control_test else 'app'} "
                f"TCP port at {app_host}:{port}: {error}",
                file=output,
                flush=True,
            )
            time.sleep(2)
    else:
        raise RuntimeError(
            f"{'Control server' if is_control_test else 'App'} TCP port did not "
            f"become reachable at "
            f"{app_host}:{port}: {last_error}"
        )

    if is_control_test:
        return

    # Give every agent the same one-request baseline and start agents whose
    # application initializes only while handling its first request.
    initial_url = f"http://{app_host}:{port}/"
    with requests.Session() as session:
        session.trust_env = False
        while True:
            remaining_seconds = deadline - time.monotonic()
            if remaining_seconds <= 0:
                raise RuntimeError(f"Startup deadline expired waiting for {initial_url}")
            response = session.get(
                initial_url,
                timeout=remaining_seconds,
                allow_redirects=False,
            )
            print(
                f"Initial request completed with HTTP {response.status_code}",
                file=output,
                flush=True,
            )
            if response.status_code not in (502, 503, 504):
                return
            time.sleep(min(1, max(0, deadline - time.monotonic())))


def wait_for_startup_config(test_name: str, output, deadline: float) -> None:
    if test_name in TESTS_WITHOUT_STARTUP_CONFIG:
        return

    core_host = os.environ.get("CORE_HOST", "core")
    remaining_seconds = deadline - time.monotonic()
    if remaining_seconds <= 0:
        raise RuntimeError("Startup deadline expired before config delivery")

    core = CoreApi(
        token=token_for(test_name),
        core_url=f"http://{core_host}:3000",
        test_name=test_name,
    )
    core.wait_for_config_delivery(timeout_seconds=remaining_seconds)
    print(
        "Agent fetched its startup configuration and firewall lists",
        file=output,
        flush=True,
    )


def test_environment(test_name: str) -> dict[str, str]:
    environment = os.environ.copy()
    app_host = test_name
    environment.update(
        {
            "PYTHONPATH": str(SERVER_TESTS),
            "PYTHONUNBUFFERED": "1",
            "PYTHONIOENCODING": "utf-8",
            "TEST_SERVER_HOST": app_host,
            "TEST_CONTROL_SERVER_HOST": app_host,
            "TEST_CORE_HOST": os.environ.get("CORE_HOST", "core"),
            "TEST_DNS_MOCK_URL": "",
            "TEST_APP_LOG_FILE": "",
        }
    )
    if test_name in {"test-stored-ssrf", "test-stored-ssrf-no-context"}:
        environment["TEST_DNS_MOCK_URL"] = f"http://dns-mock-{test_name}:8053"
    if test_name == "test-logs-sensitive-data":
        environment["TEST_APP_LOG_FILE"] = str(
            Path(os.environ["TEST_LOG_DIR"]) / "test-logs-sensitive-data.log"
        )
    return environment


def run_test(test_name: str) -> dict:
    started = time.monotonic()
    log_path = RESULTS / f"{test_name}.log"
    app_host = test_name
    app_port = os.environ.get("APP_PORT", "8080")
    startup_timeout = int(os.environ.get("STARTUP_TIMEOUT", "600"))
    startup_deadline = time.monotonic() + startup_timeout
    test_started_ns = None

    with log_path.open("w", encoding="utf-8", errors="replace") as output:
        try:
            wait_for_app(test_name, app_host, output, startup_deadline)
            if not test_name.startswith("control-test-"):
                wait_for_startup_config(test_name, output, startup_deadline)

            command = [
                sys.executable,
                str(SERVER_TESTS / test_name / "test.py"),
                "--test_name",
                test_name,
                "--server_port",
                app_port,
                "--token",
                token_for(test_name),
            ]
            if test_name.startswith("control-test-"):
                command.extend(
                    ["--control_server_port", control_server_port()]
                )

            test_started_ns = time.time_ns()
            result = subprocess.run(
                command,
                cwd=SERVER_TESTS,
                env=test_environment(test_name),
                stdout=output,
                stderr=subprocess.STDOUT,
                check=False,
                timeout=TEST_TIMEOUT_SECONDS,
            )
            exit_code = result.returncode
            error = "" if exit_code == 0 else f"Exit code {exit_code}"
        except subprocess.TimeoutExpired:
            exit_code = 1
            error = f"Test timed out after {TEST_TIMEOUT_SECONDS} seconds"
            print(error, file=output, flush=True)
        except Exception as exception:
            traceback.print_exc(file=output)
            exit_code = 1
            error = str(exception)

    result = {
        "test": test_name,
        "status": "PASS" if exit_code == 0 else "FAIL",
        "duration_seconds": round(time.monotonic() - started, 2),
        "error": error,
        "log": str(log_path),
        "test_started_ns": test_started_ns,
        "test_finished_ns": time.time_ns(),
    }
    return result


def read_log(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError as error:
        return f"Could not read {path}: {error}\n"


def tail(path: Path, line_count: int = 200) -> str:
    return "".join(read_log(path).splitlines(keepends=True)[-line_count:])


def format_assertion(assertion: str, test_name: str) -> str:
    text = escape(assertion[:1000] + ("... (truncated)" if len(assertion) > 1000 else ""))
    source_url = os.environ.get("TEST_SOURCE_URL", "")
    prefix = re.match(r"^\[line \d+(?:\s*\u2192\s*line \d+)*\]", text)
    if source_url and prefix:
        test_url = escape(f"{source_url}/{test_name}/test.py")
        linked_prefix = re.sub(
            r"line (\d+)",
            lambda match: f'<a href="{test_url}#L{match[1]}">{match[0]}</a>',
            prefix[0],
        )
        text = linked_prefix + text[prefix.end():]
    return text


def read_assertions(log: str, test_name: str) -> list[str]:
    prefix = f"{AssertionCollector.FAILURE_MARKER} "
    messages = [line.removeprefix(prefix) for line in log.splitlines() if line.startswith(prefix)]
    _, traceback_header, trace = log.rpartition("Traceback (most recent call last):\n")
    if not traceback_header:
        return messages

    lines = []
    trace_lines = iter(trace.splitlines())
    for line in trace_lines:
        frame = re.fullmatch(r'  File "(.+)", line (\d+)(?:, in .+)?', line)
        if frame and frame[1].replace("\\", "/").split("/")[-2:] == [test_name, "test.py"]:
            lines.append(int(frame[2]))
        if line and not line[0].isspace():
            exception, _, message = line.partition(": ")
            if lines and exception == "AssertionError" and not next(trace_lines, "").startswith(prefix):
                messages.append(format_test_failure(message or "Assertion failed", lines))
            break
    return messages


def read_test_result(name: str) -> dict:
    result = json.loads((RESULTS / f"{name}.json").read_text(encoding="utf-8"))
    result.pop("test_started_ns", None)
    result.pop("test_finished_ns", None)
    if IS_WINDOWS:
        return result

    try:
        stats = (RESULTS / f"{name}.metrics").read_text(encoding="utf-8", errors="replace")
    except OSError:
        stats = ""
    cpu = re.search(r"^usage_usec ([0-9]+)$", stats, re.MULTILINE)
    peak = re.search(r"^([0-9]+)$", stats, re.MULTILINE)
    result["cpu_seconds"] = int(cpu[1]) / 1_000_000 if cpu else None
    result["peak_memory_bytes"] = int(peak[1]) if peak else None
    return result


def write_summary(results: list[dict], skipped: list[str]) -> None:
    ordered = sorted(results, key=lambda result: result["test"])
    passed = sum(result["status"] == "PASS" for result in ordered)
    failed = sum(result["status"] == "FAIL" for result in ordered)
    total = len(ordered) + len(skipped)

    print("\nTest Results Summary", flush=True)
    print("====================", flush=True)
    print(f"Total Tests: {total}", flush=True)
    print(f"Passed: {passed}", flush=True)
    print(f"Skipped: {len(skipped)}", flush=True)
    print(f"Failed: {failed}", flush=True)
    print("\nDetailed Results:", flush=True)
    summary = {
        "total": total,
        "passed": passed,
        "skipped": len(skipped),
        "failed": failed,
        "results": ordered,
        "skipped_tests": sorted(skipped),
    }
    (RESULTS / "summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")

    failed_logs = {
        result["test"]: read_log(Path(result["log"]))
        for result in ordered if result["status"] == "FAIL"
    }
    failed_assertions = {
        test_name: read_assertions(log, test_name)
        for test_name, log in failed_logs.items()
    }
    metric_columns = [] if IS_WINDOWS else ["CPU time", "Peak memory"]
    columns = ["Test", "Status", "Duration", *metric_columns, "Error"]
    markdown = [
        "## Test Results Summary",
        "",
        f"- **Total Tests:** {total}",
        f"- **Passed:** {passed}",
        f"- **Skipped:** {len(skipped)}",
        f"- **Failed:** {failed}",
        "",
        "| " + " | ".join(columns) + " |",
        "|" + "---|" * len(columns),
    ]
    for result in ordered:
        status = ":white_check_mark: PASS" if result["status"] == "PASS" else ":x: FAIL"
        row = [result["test"], status, f"{result['duration_seconds']:.2f}s"]
        metrics = ""
        if metric_columns:
            cpu = result.get("cpu_seconds")
            peak = result.get("peak_memory_bytes")
            cpu_time = f"{cpu:.3f}s" if cpu is not None else "N/A"
            peak_memory = f"{peak / 1024**2:.1f} MiB" if peak is not None else "N/A"
            row.extend([cpu_time, peak_memory])
            metrics = f"  CPU time: {cpu_time}  Peak memory: {peak_memory}"
        print(
            f"{result['test']:<55} {result['status']:<5} "
            f"{result['duration_seconds']:>8.2f}s{metrics} {result['error']}",
            flush=True,
        )
        error = result["error"].replace("|", "\\|").replace("\n", "<br>")
        assertions = failed_assertions.get(result["test"], [])
        if assertions:
            error = f"{len(assertions)} assertion(s) failed (see details)"
        row.append(error)
        markdown.append("| " + " | ".join(row) + " |")
    skipped_metrics = ["N/A"] * len(metric_columns)
    for test_name in sorted(skipped):
        print(f"{test_name:<55} SKIP       N/A Skipped", flush=True)
        row = [test_name, ":fast_forward: SKIP", "N/A", *skipped_metrics, "Skipped"]
        markdown.append("| " + " | ".join(row) + " |")
    markdown.append("")
    for result in ordered:
        if result["status"] == "FAIL":
            assertions = failed_assertions[result["test"]]
            detail = "failure log"
            if assertions:
                detail = "1 assertion" if len(assertions) == 1 else f"{len(assertions)} assertions"
            markdown.extend([
                "<details>",
                f"<summary><strong>FAIL</strong> {escape(result['test'])} ({detail})</summary>",
                "",
            ])
            if assertions:
                markdown.append("<ol>")
                for assertion in assertions:
                    markdown.append(f"<li>{format_assertion(assertion, result['test'])}</li>")
                markdown.extend(["</ol>", ""])
            else:
                log = "".join(failed_logs[result["test"]].splitlines(keepends=True)[-200:])
                markdown.extend([
                    "Failure log (last 200 lines):", "",
                    f"<pre>{escape(log)}</pre>", "",
                ])
            markdown.extend(["</details>", ""])
    (RESULTS / "summary.md").write_text("\n".join(markdown), encoding="utf-8")

    failures = "\n".join(result["test"] for result in ordered if result["status"] == "FAIL")
    (RESULTS / "failures.txt").write_text(
        failures + ("\n" if failures else ""), encoding="utf-8"
    )


def check_for_app_crashes() -> int:
    summary = json.loads((RESULTS / "summary.json").read_text(encoding="utf-8"))
    results = {result["test"]: result for result in summary["results"]}
    crashed = set()
    for line in (RESULTS / "app-logs.txt").read_text(encoding="utf-8", errors="replace").splitlines():
        if not re.search(r"Segmentation fault|core dumped|SIGSEGV", line, re.IGNORECASE):
            continue
        service, separator, message = line.partition("|")
        test_name = service.strip().rsplit("-", 1)[0]
        if not separator or test_name not in results:
            continue
        result = results[test_name]
        result["status"] = "FAIL"
        if test_name not in crashed:
            result["error"] = "; ".join(filter(None, [result["error"], "Application process crashed"]))
        with Path(result["log"]).open("a", encoding="utf-8") as output:
            print(f"\n{AssertionCollector.FAILURE_MARKER} Application process crashed: {message.strip()}", file=output)
        crashed.add(test_name)

    write_summary(list(results.values()), summary["skipped_tests"])
    return 1 if crashed else 0


def main() -> int:
    tests = csv_values("SUITE_TESTS")
    skipped = csv_values("SUITE_SKIPPED_TESTS")

    if sys.argv[1:] == ["--summarize"]:
        results = [read_test_result(name) for name in tests]
        write_summary(results, skipped)
        SUITE_COMPLETE.touch()
        return 1 if any(result["status"] == "FAIL" for result in results) else 0

    if len(sys.argv) == 3 and sys.argv[1] == "--test" and sys.argv[2] in tests:
        result = run_test(sys.argv[2])
        (RESULTS / f"{result['test']}.json").write_text(json.dumps(result), encoding="utf-8")
        print(f"{result['status']} {result['test']} ({result['duration_seconds']:.2f}s)", flush=True)
        if result["status"] == "FAIL":
            print(f"--- {result['test']} log ---", flush=True)
            print(tail(Path(result["log"])), end="", flush=True)
            print(f"--- end {result['test']} log ---", flush=True)
        return 0 if result["status"] == "PASS" else 1

    if sys.argv[1:]:
        raise ValueError(f"Unknown suite runner arguments: {sys.argv[1:]}")

    RESULTS.mkdir(parents=True, exist_ok=True)
    SETUP_COMPLETE.unlink(missing_ok=True)
    SUITE_COMPLETE.unlink(missing_ok=True)

    setup_started = time.monotonic()
    test_name = tests[0] if tests else "suite-setup"
    try:
        if tests:
            with connect_to_database() as database:
                prepare_database_role(database)
                for test_name in tests:
                    run_setup(test_name, database)
    except Exception as exception:
        setup_seconds = round(time.monotonic() - setup_started, 2)
        log_path = RESULTS / "suite-setup.log"
        log_path.write_text(traceback.format_exc(), encoding="utf-8")
        result = {
            "test": test_name,
            "status": "FAIL",
            "duration_seconds": setup_seconds,
            "error": str(exception),
            "log": str(log_path),
        }
        write_summary([result], skipped)
        print(f"SETUP FAILED: {exception}", flush=True)
        return 1

    setup_seconds = round(time.monotonic() - setup_started, 2)
    print(f"SETUP COMPLETE ({setup_seconds:.2f}s)", flush=True)
    SETUP_COMPLETE.touch()

    while True:
        time.sleep(3600)


if __name__ == "__main__":
    try:
        raise SystemExit(check_for_app_crashes() if sys.argv[1:] == ["--check-app-logs"] else main())
    except Exception as exception:
        print(f"Suite runner failed: {exception}", file=sys.stderr, flush=True)
        raise
