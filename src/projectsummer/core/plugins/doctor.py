"""Local installation checks for both entry points."""

from projectsummer.core.doctor import Diagnosis, diagnose
from projectsummer.core.registry import plugin


@plugin(category="setup")
def doctor() -> Diagnosis:
    """Check setup, import progress and dependencies offline without changing the library.

    Returns:
        Each check and the next step for any problems found.
    """
    return diagnose()
