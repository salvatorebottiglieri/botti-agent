"""The shared fakes are only worth reusing if their contract is pinned.

A fake that stops accumulating or answers facts it was not asked for must fail
a test here, instead of quietly passing every test that builds on it.
"""

from __future__ import annotations

from cortex.memory.inference.models import CPTRow
from cortex.memory.inference.network import CellKey
from cortex.memory.models import Fact, FactType

from .conftest import FakeCPTStore, FakeFactRepository


async def test_the_cpt_store_accumulates_one_count_per_observation() -> None:
    store = FakeCPTStore()
    key: CellKey = ("location", "day|weekday")

    await store.observe("location", "day|weekday", "home")
    await store.observe("location", "day|weekday", "home")

    assert store.rows[key] == CPTRow(counts={"home": 2})
    assert (await store.load())[key].counts == {"home": 2}


async def test_the_repository_answers_only_the_type_it_was_asked() -> None:
    location = Fact(
        type=FactType.LOCATION, symbolic_repr="location.home", payload={"place": "home"}
    )
    activity = Fact(
        type=FactType.ACTIVITY, symbolic_repr="activity.coding", payload={"name": "coding"}
    )
    repo = FakeFactRepository([location, activity])

    assert await repo.get_by_type(FactType.LOCATION) == [location]
    assert await repo.get_by_type(FactType.ACTIVITY) == [activity]
    assert [fact_type for fact_type, _ in repo.calls] == [FactType.LOCATION, FactType.ACTIVITY]
