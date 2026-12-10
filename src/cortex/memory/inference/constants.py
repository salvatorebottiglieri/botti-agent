"""The inference's calibration: the three numbers that decide when the model trusts data and how loudly it speaks.

Not the sub-package's only magic numbers: the clock's boundaries live with the mapping that reads them (`evidence.py`), and the read widths with the service that reads them (`service.py`).
"""

from datetime import timedelta

# Observations a cell needs before it outranks its hand-written prior.
SAMPLE_THRESHOLD = 20

# Event salience of `context.inferred`: context, not news.
CONTEXT_SALIENCE = 0.3

# How far before `now` a calendar fact still counts as a meeting in progress.
MEETING_WINDOW = timedelta(hours=1)
