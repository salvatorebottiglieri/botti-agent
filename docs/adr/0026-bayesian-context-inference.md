# Latent-context inference: a NumPy Bayesian network inside Memory

## Status

Accepted (2026-12-09). Implemented by #121. Spec: `docs/specs/bayesian-context.md`.
Design: `docs/design/bayesian-context.md`. Vocabulary: `CONTEXT.md`
(`## Context inference`).

## Context

Cortex knows *what happened* — a minion event becomes a Fact with a location, an
activity, a calendar entry — and it does not know *what the user is probably
doing*. Each reasoning step the model receives the raw evidence and synthesizes
the state itself: expensive, uncalibrated, and impossible to inspect or correct
afterwards. `AmbientContext` reports the last location and activity; it does not
report a probability over `working / commuting / resting / socialising /
sleeping`.

Issue #121 asked for a small discrete Bayesian network between the minion-derived
evidence and the symbolic/LLM stack. Two of its premises were false against
`origin/develop@7ae1230`, and both change the design:

- **`FactType.CONTEXT` does not exist** (`src/cortex/memory/models.py`). The
  enum has fifteen members and `CONTEXT` is not one of them.
- **There is no `Recommender`.** `grep -rn "class Recommender" src/cortex`
  finds nothing; what exists is a `recommendation.executed` branch in
  `src/cortex/execution/module.py`. The only consumer is
  `ContextProvider.get_memory_context()`.

So three questions had to be answered before writing code: what computes the
posterior, where it lives, and what it is stored as.

## Decision 1 — the kernel is ~150 lines of NumPy, not `pgmpy`

The network has six discrete nodes and a 480-cell joint. Variable elimination
over that is an array multiply and a `sum` per hidden variable.

`pgmpy` would add `scipy`, `pandas`, `networkx`, `torch`, `statsmodels` and
`joblib` to the install graph — a model-training stack for a table with 30 rows.
Cortex's dependency posture is deliberately lean (asyncpg over an ORM, raw
migrations over Alembic, in-memory bus over Redis) and `numpy` is already a
dependency for the reservoir (ADR-0001), so the kernel adds nothing to install.

Also rejected: hand-rolled enumeration of the full joint (it works today and
would silently become exponential the day a seventh node lands — variable
elimination is the same code and stays linear in the treewidth).

Consequence, accepted: we own the correctness of the kernel, so the spec's first
invariant is *the elimination answer equals a brute-force enumeration of the
joint* — computed by the test, not by us.

## Decision 2 — the package is `cortex.memory.inference`, not `cortex.learning.bayes`

The research doc's tentative layout put it in Learning, next to the reservoir.
That layout predates the code: `cortex.learning.patterns.projection` imports
`cortex.memory.models`, so a `memory → learning` edge makes a sibling cycle that
the `acyclic_siblings` contract in `pyproject.toml` refuses — and the cycle would
be the smaller half of the problem, because the posterior *is* derived memory
knowledge about the same facts Memory already owns.

Also rejected: a new top-level module. That would cost a `layers` entry, an
`acyclic_siblings` ancestor, a new protected contract and a new line in the
shared kernel's forbidden list, for 150 lines that only Memory calls.

Consequence: `MemoryContext` gains a field, `ContextProvider` gains one optional
dependency, and the module boundary is unchanged.

## Decision 3 — `FactType.CONTEXT` is added; the posterior is not a `CONCEPT`

The issue asked for the posterior to be persisted as a `FactType.CONTEXT` fact.
The enum member did not exist, so there were three ways out: add it, ride
`CONCEPT`, or ride `CUSTOM`.

`CONCEPT` is rejected because it already means something else and that meaning is
load-bearing: `Concept` is the Datalog-validated derived abstraction, stored in
`concepts` with a `proof_chain`, a `validated` flag and `source_facts`
(ADR-0007). A posterior is not validated by a proof engine and has a
distribution rather than a proof. Two concepts sharing a word is how the
vocabulary rots.

`CUSTOM` is rejected because it is the absence of a decision: nothing can query
for the posterior, the memory context cannot filter it out, and a user browsing
their facts sees "custom".

Adding `CONTEXT` is an **additive contract change**: `facts.type` is
`VARCHAR(50)` with no `CHECK` constraint (`003_facts.sql`), so no data migration
is needed, and the enum is read back through `FactType(...)` only in paths that
already handle unknown values. It is written down here and in `CONTEXT.md`
because it is vocabulary, not because it is risky.

The payload is part of the contract too: `{"state": <argmax>, "distribution":
{<state>: <p>}, "evidence": {<node>: <value>}, "samples": {<node>: <n>}}`. It is
a new key set on a new type, so an older reader sees a fact it does not
understand rather than a fact it misreads.

## Decision 4 — `bn_cpts` holds Dirichlet counts; `samples_seen` is derived

The issue sketched `(node, parent_state, distribution_jsonb, samples_seen,
updated_at)`. The table instead holds `(node, parent_state, counts, updated_at)`.

A stored normalisation is not the sufficient statistic of the online update: the
moment it is written, the number of observations behind it is all that separates
"0.9 from 9 samples" from "0.9 from 900". Storing counts and normalising at read
time keeps the update a plain increment and makes the threshold comparison
(`samples_seen >= N`) exact.

`samples_seen` is `sum(counts)` and is therefore not a column. A derived duplicate
is one more thing that can drift from the truth beside it, and there is no
`CHECK` that can hold it to the counts in Postgres.

## Decision 5 — `FactStore.store_inferred` is the only confidence bypass

`FactStore.add_fact` hands every fact's confidence to the evidence engine
(ADR-0013), which recomputes it as a logit update over evidence rows. For a
posterior that is a category error: the engine would map `P(sleeping)=0.9` to
`0.71` and destroy exactly the calibration this feature exists to provide.

So `add_fact` is untouched and one narrow seam is added beside it:
`FactStore.store_inferred(fact)`, which upserts a derived posterior and writes its
confidence as given. It **refuses every type but `CONTEXT`** — that refusal is
the invariant that keeps the exception from spreading to the facts the engine
genuinely owns.

## Consequences

- Six nodes, hand-crafted structure, `≤ 10` as the issue asks. Structure learning
  is deferred; a wrong DAG is the known failure mode and the two labelled-period
  tests are the guard rail.
- Only the generative cells (`location`, `activity`) are learned. The diagnostic
  layer (`user_state`) is hand-written and never learned, because v1 has no label
  for the latent state and a learned diagnostic CPT would train on the model's
  own posterior. This is invariant 3 in the spec.
- Learning happens once per reasoning step (inside `infer`), not per sensor
  event: turn-weighted counts, not dwell-weighted. Accepted for v1 and stated in
  the spec's architecture notes rather than hidden.
- The threshold is a discontinuity. A cell crossing `SAMPLE_THRESHOLD` jumps from
  its hand-written prior to its empirical distribution with no blend, so the
  posterior can move in one step. Accepted for v1 — the alternative is a
  smoothing scheme whose prior weight is another number to tune. The mitigation
  is the bounded `user_state` table (max 0.90), so no learned cell can hand the
  latent layer a certainty.
- No new dependency, no new module, no new scheduler, one new table, one new
  enum member, one new event, one new bundle field.
