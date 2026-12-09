"""The numeric constants of latent-context inference — the only home of magic numbers."""

from datetime import timedelta

# Observations a cell needs before it outranks its hand-written prior.
SAMPLE_THRESHOLD = 20

# Event salience of `context.inferred`: context, not news.
CONTEXT_SALIENCE = 0.3

# How far before `now` a calendar fact still counts as a meeting in progress.
MEETING_WINDOW = timedelta(hours=1)
