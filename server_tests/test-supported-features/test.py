from core_api import CoreApi
from testlib import TestServer, init_server_and_core

"""
Agents report the features they support in the `started` event

This test verifies that:
1. The `started` event has a `supportedFeatures` property
2. It is a non-empty array of non-empty strings
3. It has no duplicates
"""


def run_test(s: TestServer, c: CoreApi):
    assert c.wait_for_new_events(10, 0, "started"), "Expected a startup event"
    event = c.get_events("started")[-1]

    features = event.get("supportedFeatures")
    assert isinstance(features, list), (
        f"Expected supportedFeatures to be an array, got {features!r}"
    )
    assert features, "Expected supportedFeatures to not be empty"
    assert all(isinstance(feature, str) for feature in features), (
        f"Expected supportedFeatures to only contain strings, got {features!r}"
    )
    assert all(feature for feature in features), (
        f"Expected supportedFeatures to not contain empty strings, got {features!r}"
    )
    assert len(set(features)) == len(features), (
        f"Expected supportedFeatures to not contain duplicates, got {features!r}"
    )


if __name__ == "__main__":
    _, s, c = init_server_and_core()
    run_test(s, c)
