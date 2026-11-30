"""Start email tasks without making the request wait for them."""
from concurrent.futures import ThreadPoolExecutor

from core.config import settings
from logger import logger

_executor = ThreadPoolExecutor(max_workers=2, thread_name_prefix="email")


def _run(task, args: tuple) -> None:
    result = task.apply(args=args)
    if result.failed():
        logger.error("Background task %s failed: %s", task.name, result.result)


def dispatch_email(task, *args) -> None:
    """
    Run an email task in this process, or queue it when EMAIL_DELIVERY=celery.

    Celery only sends emails while a worker is running. Never raises: an email
    problem must not fail a booking, payment or registration already saved.
    """
    try:
        if settings.EMAIL_DELIVERY == "celery":
            task.delay(*args)
        else:
            _executor.submit(_run, task, args)
    except Exception:
        logger.exception("Could not dispatch %s", task.name)
