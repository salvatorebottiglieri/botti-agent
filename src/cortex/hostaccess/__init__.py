"""The host access sidecar: a separate process that owns the host's policy.

It runs with the user's identity, imports the wire vocabulary from
`cortex.shared.access` and executes the four filesystem tools through the tools
door. The container never imports it (L6): the layer and `forbidden` contracts
in `pyproject.toml` make that a check, not a convention.
"""

from cortex.hostaccess.audit import AuditLog, AuditRecord
from cortex.hostaccess.policy import (
    AccessPolicy,
    PolicyDecision,
    PolicyError,
    decide,
    load_policy,
)
from cortex.hostaccess.server import create_access_app
from cortex.hostaccess.service import AccessService

__all__ = [
    "AccessPolicy",
    "AccessService",
    "AuditLog",
    "AuditRecord",
    "PolicyDecision",
    "PolicyError",
    "create_access_app",
    "decide",
    "load_policy",
]
