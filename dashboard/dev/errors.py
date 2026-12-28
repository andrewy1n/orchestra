from __future__ import annotations

from orchestra.tools.errors import OrchestraError


class DashboardDevError(OrchestraError, RuntimeError):
    """A dashboard preview, seed, or frontend preparation step failed."""
