"""The CPT store: no latent cell, ever, and one atomic increment (invariant 3).

The database is faked at the injected session factory (the repo convention of
`tests/unit/rules/test_queue.py`), so what is pinned is the statements and the
refusals — in particular that a refusal happens *before* the factory is asked for
a connection, which is what keeps `user_state` out of `bn_cpts` by construction.
"""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock

import pytest

from cortex.db.session import DbSession
from cortex.memory.inference import structure
from cortex.memory.inference.models import CPTRow
from cortex.memory.inference.store import PostgresCPTStore

NON_LEARNABLE = [name for name in structure.NODES if name not in structure.LEARNABLE_NODES]


@pytest.fixture
def mock_session():
    session = MagicMock()
    session.__aenter__ = AsyncMock(return_value=session)
    session.__aexit__ = AsyncMock(return_value=None)
    session.fetchrow = AsyncMock()
    session.fetch = AsyncMock()
    session.execute = AsyncMock()
    return session


@pytest.fixture
def store(mock_session):
    factory = MagicMock(return_value=mock_session)
    return PostgresCPTStore(session_factory=factory), factory, mock_session


class TestInterface:
    def test_the_default_session_factory_is_the_shared_db_session(self):
        assert PostgresCPTStore()._session_factory is DbSession


class TestObserveRefusals:
    """Invariant 3: only a cell every one of whose variables is observed is learned."""

    def test_the_non_learnable_set_is_read_off_the_structure(self):
        """Guard against a vacuous parametrisation below."""
        assert set(NON_LEARNABLE) == {"part_of_day", "day_type", "calendar", "user_state"}

    @pytest.mark.parametrize("node", NON_LEARNABLE)
    async def test_observe_refuses_every_node_outside_the_learnable_set(self, store, node):
        cpt_store, factory, session = store
        with pytest.raises(ValueError, match=node):
            await cpt_store.observe(node, "", "whatever")
        # The refusal is before the connection: no statement, no session.
        factory.assert_not_called()
        session.execute.assert_not_awaited()
        session.fetchrow.assert_not_awaited()
        session.fetch.assert_not_awaited()

    async def test_observe_refuses_the_latent_state_by_name(self, store):
        cpt_store, factory, _ = store
        with pytest.raises(ValueError, match="user_state"):
            await cpt_store.observe("user_state", "home|day|free", "sleeping")
        factory.assert_not_called()

    async def test_observe_refuses_a_child_outside_the_nodes_values(self, store):
        cpt_store, factory, session = store
        with pytest.raises(ValueError, match="beach"):
            await cpt_store.observe("location", "day|weekday", "beach")
        factory.assert_not_called()
        session.execute.assert_not_awaited()

    async def test_observe_refuses_a_parent_state_that_is_not_declared(self, store):
        cpt_store, factory, session = store
        with pytest.raises(ValueError, match="someday"):
            await cpt_store.observe("location", "day|someday", "home")
        factory.assert_not_called()
        session.execute.assert_not_awaited()


class TestObserve:
    @pytest.mark.parametrize(
        ("node", "parent_state", "child"),
        [
            ("location", "day|weekday", "home"),
            ("location", "night|weekend", "outside"),
            ("activity", "home|day", "idle"),
            ("activity", "outside|night", "leisure"),
        ],
    )
    async def test_observe_accepts_a_learnable_cell_in_one_statement(
        self, store, node, parent_state, child
    ):
        cpt_store, factory, session = store
        await cpt_store.observe(node, parent_state, child)
        assert factory.call_count == 1
        assert session.execute.await_count == 1
        session.fetchrow.assert_not_awaited()
        statement, *params = session.execute.await_args.args
        assert "INSERT INTO bn_cpts" in statement
        assert "ON CONFLICT (node, parent_state) DO UPDATE" in statement
        assert params == [node, parent_state, child]

    async def test_the_increment_is_one_statement_not_a_read_then_write(self, store):
        """A retry cannot lose a count if the increment never leaves SQL."""
        cpt_store, _, session = store
        await cpt_store.observe("location", "day|weekday", "home")
        session.fetchrow.assert_not_awaited()
        session.fetch.assert_not_awaited()
        assert session.execute.await_count == 1


class TestLoad:
    async def test_load_returns_rows_keyed_by_cell_with_derived_samples(self, store):
        cpt_store, factory, session = store
        session.fetch.return_value = [
            {"node": "location", "parent_state": "day|weekday", "counts": {"home": 12, "work": 8}},
            {"node": "activity", "parent_state": "home|day", "counts": {"idle": 3}},
        ]
        rows = await cpt_store.load()
        assert factory.call_count == 1
        session.fetch.assert_awaited_once()
        assert set(rows) == {("location", "day|weekday"), ("activity", "home|day")}
        assert rows[("location", "day|weekday")] == CPTRow(
            node="location", parent_state="day|weekday", counts={"home": 12, "work": 8}
        )
        # `samples_seen` is the sum of the counts, never a stored column.
        assert rows[("location", "day|weekday")].samples_seen == 20
        assert rows[("activity", "home|day")].samples_seen == 3

    async def test_load_of_an_empty_table_is_an_empty_dict(self, store):
        cpt_store, _, session = store
        session.fetch.return_value = []
        assert await cpt_store.load() == {}

    async def test_load_refuses_a_row_naming_the_latent_state(self, store):
        """A row the store should never have written is loud, not silently dropped."""
        cpt_store, _, session = store
        session.fetch.return_value = [
            {"node": "user_state", "parent_state": "home|day|free", "counts": {"sleeping": 3}}
        ]
        with pytest.raises(ValueError, match="user_state"):
            await cpt_store.load()

    async def test_load_refuses_a_row_with_an_unknown_child_state(self, store):
        cpt_store, _, session = store
        session.fetch.return_value = [
            {"node": "location", "parent_state": "day|weekday", "counts": {"moon": 3}}
        ]
        with pytest.raises(ValueError, match="moon"):
            await cpt_store.load()

    async def test_load_refuses_a_row_for_a_node_outside_the_structure(self, store):
        cpt_store, _, session = store
        session.fetch.return_value = [{"node": "mood", "parent_state": "", "counts": {"happy": 1}}]
        with pytest.raises(ValueError, match="mood"):
            await cpt_store.load()
