import logging
from fastapi import FastAPI, Request, Response
from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
from pathlib import Path
from typing import Final
from time import perf_counter


LOGGING_DIR: Final[Path] = Path(__file__).resolve().parent.parent.parent / "logs"
LOGGING_DIR.mkdir(exist_ok=True)


logging.basicConfig(
    level=logging.INFO,
    format="[%(levelname)s, %(asctime)s] - %(message)s",
    datefmt="%H:%M",
    filename=str(LOGGING_DIR / "api_logs.txt")
)


logger = logging.getLogger(__name__)


class LoggingMiddleware(BaseHTTPMiddleware):
    def __init__(self, app: FastAPI, slow_threshold_ms: int = 500) -> None:
        super().__init__(app)
        self.slow_threshold_ms = slow_threshold_ms

    def _format_logging_message(self, request: Request, response: Response, time_ms: int) -> str:
        message: str = f"{request.method} {request.url.path} {response.status_code}"

        if time_ms >= self.slow_threshold_ms:
            message = f"[SLOW REQUEST - {time_ms:.0f}ms]" + " " + message

        if response.status_code >= 400:
            error_detail: str = getattr(request.state, "error_detail", "no detail")
            message = message + " " + f"{error_detail}"

        return message

    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        start_time: float = perf_counter()

        try:
            response: Response = await call_next(request)
        except Exception:
            logger.exception("Error: %s %s", request.method, request.url.path)
            raise

        time_elapsed_ms: int = int((perf_counter() - start_time) * 1000)

        message: str = self._format_logging_message(request, response, time_elapsed_ms)
        if response.status_code >= 500:
            logger.log(level=logging.ERROR,
                       msg=message)
        else:
            logger.log(level=logging.INFO,
                       msg=message)

        return response