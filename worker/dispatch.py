"""Send emails in the background without making the request wait for them."""
import time
from concurrent.futures import ThreadPoolExecutor

from logger import logger

_MAX_ATTEMPTS = 4
_RETRY_DELAY_SECONDS = 2

_executor = ThreadPoolExecutor(max_workers=2, thread_name_prefix="email")


def _run(task, args: tuple) -> None:
    for attempt in range(1, _MAX_ATTEMPTS + 1):
        try:
            task(*args)
            return
        except Exception as exc:
            if attempt == _MAX_ATTEMPTS:
                logger.error(
                    "Email task %s failed after %d attempts: %s",
                    task.__name__, attempt, exc,
                )
                return
            logger.warning(
                "Email task %s failed (attempt %d of %d), retrying",
                task.__name__, attempt, _MAX_ATTEMPTS,
            )
            time.sleep(_RETRY_DELAY_SECONDS)


def dispatch_email(task, *args) -> None:
    """
    Run an email task on a background thread in this process.

    Needs no Celery worker or Redis. Never raises: an email problem must not
    fail a booking, payment or registration already saved.
    """
    try:
        _executor.submit(_run, task, args)
    except Exception:
        logger.exception("Could not dispatch %s", task.__name__)
