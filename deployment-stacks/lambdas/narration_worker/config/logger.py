"""logger config"""

import logging
import os


def configure_logger(name: str) -> logging.Logger:
    """Set the log level for the Lambda and return the logger for *name*.

    The Lambda runtime already attaches a handler to the root logger, so only
    the level is set here; module loggers (``logging.getLogger(__name__)``)
    propagate to it.
    """
    logging.getLogger().setLevel(os.getenv("LOGGING_LEVEL") or logging.INFO)
    return logging.getLogger(name)
