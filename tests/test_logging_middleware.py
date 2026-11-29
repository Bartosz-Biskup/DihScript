import logging
from collections.abc import Iterator
from logging import LogRecord

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from httpx import Response

import api.logging_middleware as lm
from api.exception_handlers import register_exception_handlers
from api.logging_middleware import LoggingMiddleware
from services.exceptions import NotFoundException, ServiceException


def make_client(slow_threshold_ms: int = 10_000) -> TestClient:
    app = FastAPI()

    @app.get("/200", status_code=200)
    def healthy_endpoint() -> dict[str, str]:
        return {"message": "some details"}

    @app.get("/300", status_code=300)
    def moved_endpoint() -> dict[str, str]:
        return {"message": "moved"}

    @app.get("/not-found-exception")
    def not_found() -> dict[str, str]:
        raise NotFoundException("Info about not found exception")

    @app.get("/500-handled-exception")
    def handled_exception() -> None:
        raise ServiceException("Some info")

    @app.get("/500-unhandled-exception")
    def unhandled_exception() -> None:
        raise RuntimeError("Some info")

    register_exception_handlers(app)
    app.add_middleware(LoggingMiddleware, slow_threshold_ms=slow_threshold_ms)

    return TestClient(app=app, raise_server_exceptions=False, follow_redirects=False)


def get_middleware_records(caplog: pytest.LogCaptureFixture) -> list[LogRecord]:
    return [record for record in caplog.records if record.name == lm.logger.name]


@pytest.mark.parametrize(
    "path, expected_status, expected_level, expected_log, expected_body",
    [
        ("/200", 200, logging.INFO, "GET /200 200", {"message": "some details"}),
        ("/300", 300, logging.INFO, "GET /300 300", {"message": "moved"}),
        (
            "/not-found-exception",
            404,
            logging.INFO,
            "GET /not-found-exception 404 Info about not found exception",
            {"detail": "Info about not found exception"},
        ),
        (
            "/500-handled-exception",
            500,
            logging.ERROR,
            "GET /500-handled-exception 500 Some info",
            {"detail": "Service error"},
        ),
    ],
    ids=["ok", "multiple-choices", "not-found", "handled-server-error"],
)
def test_request_is_logged_once_and_api_response_matches_contract(
    caplog: pytest.LogCaptureFixture,
    path: str,
    expected_status: int,
    expected_level: int,
    expected_log: str,
    expected_body: dict[str, str],
) -> None:
    caplog.set_level(logging.INFO)
    client: TestClient = make_client()

    response: Response = client.get(path)

    (record,) = get_middleware_records(caplog)
    assert response.status_code == expected_status
    assert response.json() == expected_body
    assert record.levelno == expected_level
    assert record.getMessage() == expected_log


@pytest.mark.parametrize(
    "end_tick, threshold_ms, expected_log",
    [
        (100.0, 10_000, "[SLOW REQUEST - 100000ms] GET /200 200"),
        (0.5, 500, "[SLOW REQUEST - 500ms] GET /200 200"),
        (1.0, 10_000, "GET /200 200"),
    ],
    ids=["far-above-threshold", "exactly-at-threshold", "below-threshold"],
)
def test_slow_tag_is_added_only_when_elapsed_time_reaches_threshold(
    caplog: pytest.LogCaptureFixture,
    monkeypatch: pytest.MonkeyPatch,
    end_tick: float,
    threshold_ms: int,
    expected_log: str,
) -> None:
    caplog.set_level(logging.INFO)
    ticks: Iterator[float] = iter([0.0, end_tick])
    monkeypatch.setattr(lm, "perf_counter", lambda: next(ticks))
    client: TestClient = make_client(slow_threshold_ms=threshold_ms)

    response: Response = client.get("/200")

    (record,) = get_middleware_records(caplog)
    assert response.status_code == 200
    assert record.getMessage() == expected_log


def test_unhandled_exception_is_logged_with_traceback(
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.INFO)
    client: TestClient = make_client()

    response: Response = client.get("/500-unhandled-exception")

    (record,) = get_middleware_records(caplog)
    assert response.status_code == 500
    assert response.json() == {"detail": "Internal server error"}
    assert record.levelno == logging.ERROR
    assert record.getMessage() == "Error: GET /500-unhandled-exception"
    assert record.exc_info is not None
    assert str(record.exc_info[1]) == "Some info"