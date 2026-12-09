"""Learning module: echo state network core types and specialized readouts."""
from .encoding import MinionEventEncoder
from .module import LearningModule
from .patterns import PatternDetector, PatternMatch, PatternRule, builtin_catalogue
from .readouts import AnomalyReadout, PatternReadout, SalienceReadout
from .reservoir import (
    EchoStateNetwork,
    Readout,
    Reservoir,
)

__all__ = [
    "AnomalyReadout",
    "EchoStateNetwork",
    "LearningModule",
    "MinionEventEncoder",
    "PatternDetector",
    "PatternMatch",
    "PatternReadout",
    "PatternRule",
    "Readout",
    "Reservoir",
    "SalienceReadout",
    "builtin_catalogue",
]
