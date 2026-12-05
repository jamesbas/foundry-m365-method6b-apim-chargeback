"""Read settings from the azd environment (`azd env get-values`), read-only.

Scripts never hard-code a subscription, resource group or tenant (BUILD-SPEC Appendix A).
On the jump box, where azd usually isn't set up, scripts take the values as arguments instead.
"""

from __future__ import annotations

import json
import shutil
import subprocess


class AzdEnvError(RuntimeError):
    """The azd environment couldn't be read."""


def get_azd_env(environment: str | None = None) -> dict[str, str]:
    """Values of the selected (or named) azd environment."""
    azd = shutil.which("azd")
    if azd is None:
        raise AzdEnvError("azd isn't installed or isn't on PATH.")
    args = [azd, "env", "get-values", "--output", "json"]
    if environment:
        args += ["--environment", environment]
    result = subprocess.run(args, capture_output=True, text=True, check=False)
    if result.returncode != 0:
        raise AzdEnvError(f"Couldn't read the azd environment: {result.stderr.strip()}")
    values: dict[str, str] = json.loads(result.stdout or "{}")
    return values
