"""The production start command: check the settings ONCE, then become the web server (Phase 10, step 5).

Under `uvicorn --workers N` a worker that fails its start-up check just crashes and the supervisor starts another, forever: the
container stays up "unhealthy" instead of failing. Checking here first means a bad deployment exits at once with code 1 and the
reasons in the log (names only, never values), which any platform shows as a failed deploy. The application repeats the same checks
when it loads, so running uvicorn directly is still safe.
"""

import os
import sys

from app import logging_setup
from app.config import settings
from app.startup_checks import UnsafeConfigurationError
from app.startup_checks import enforce


def main() -> int:
    logging_setup.configure(settings.log_format)
    try:
        enforce(settings)  # the settings checks
        if settings.environment != "development":
            from app.db import engine

            with engine.connect() as connection:  # and the database-role checks
                enforce(settings, connection)
    except UnsafeConfigurationError as error:
        print(error, file=sys.stderr, flush=True)
        return 1
    command = ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--no-access-log", *sys.argv[1:]]
    os.execvp(command[0], command)
    return 0  # not reached


if __name__ == "__main__":
    sys.exit(main())
