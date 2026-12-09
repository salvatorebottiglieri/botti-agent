"""L6: the container never holds host path authority.

The check runs in a fresh interpreter on purpose: `tests/unit/hostaccess/`
imports `cortex.hostaccess` in the same process, so a `sys.modules` assertion
inside the suite would be measuring import order, not the boundary. A child
process that imports the container's surface and nothing else is the runtime
fact the `forbidden` contract stands for.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).parents[2]
CLIENT = ROOT / "src" / "cortex" / "tools" / "access_client.py"

CONTAINER_IMPORT = (
    "import sys\n"
    "import cortex.api\n"
    "import cortex.agentic\n"
    "import cortex.main\n"
    "import cortex.tools\n"
    "leaked = sorted(\n"
    "    name\n"
    "    for name in sys.modules\n"
    "    if name == 'cortex.hostaccess' or name.startswith('cortex.hostaccess.')\n"
    ")\n"
    "assert not leaked, leaked\n"
)


def test_the_container_never_imports_the_host_side():
    """Importing the container's surface leaves `cortex.hostaccess` unloaded."""
    result = subprocess.run(
        [sys.executable, "-c", CONTAINER_IMPORT],
        capture_output=True,
        text=True,
        timeout=120,
        cwd=ROOT,
    )

    assert result.returncode == 0, result.stderr


def test_the_client_names_no_host_path():
    """The container-side client receives its paths; it never names the host's."""
    if not CLIENT.exists():
        pytest.skip("cortex/tools/access_client.py lands in #203")

    source = CLIENT.read_text()

    for needle in ("access-policy", "access-token", "access-audit"):
        assert needle not in source, f"the client names a host path: {needle}"
