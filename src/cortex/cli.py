"""CLI commands for Cortex."""

from __future__ import annotations

import hashlib
import secrets
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC
from pathlib import Path
from typing import Any

import typer

cli = typer.Typer(help="Cortex CLI commands")


@asynccontextmanager
async def _connection(conn: Any) -> AsyncIterator[Any]:
    """Present the command's own asyncpg connection as the DbSession surface,
    so the ordinary repository honours ``--db-url`` instead of the shared pool."""
    yield conn


def _database_url(db_url: str | None) -> str:
    """``--db-url`` wins; the database slice is only loaded when it is absent."""
    if db_url:
        return db_url

    from cortex.config.loader import get_settings

    return get_settings().database.database_url


@cli.command("token:create", help="Create a new API token")
def token_create(
    name: str = typer.Argument(..., help="Name for this token"),
    db_url: str | None = typer.Option(None, "--db-url", help="Database URL"),
) -> None:
    """Create a new API token and store in database."""
    import asyncio
    from datetime import datetime

    import asyncpg

    async def create_token() -> None:
        # Get DB URL
        database_url = db_url
        if not database_url:
            from cortex.config.loader import get_settings

            settings = get_settings()
            database_url = settings.database.database_url

        # Connect to DB
        conn = await asyncpg.connect(database_url)

        try:
            # Generate token
            raw = f"ctx_{secrets.token_urlsafe(32)}"
            hashed = hashlib.sha256(raw.encode()).hexdigest()

            # Insert into DB
            row = await conn.fetchrow(
                """
                INSERT INTO api_keys (key_hash, name, created_at)
                VALUES ($1, $2, $3)
                RETURNING id
                """,
                hashed,
                name,
                datetime.now(UTC),
            )

            typer.echo("\n✅ Token created successfully!")
            typer.echo(f"\nToken ID: {row['id']}")
            typer.echo(f"Name: {name}")
            typer.echo("\n🔐 YOUR TOKEN (shown only once):\n")
            typer.echo(raw)
            typer.echo("\n⚠️  Save this token now. You cannot retrieve it again.")

        finally:
            await conn.close()

    asyncio.run(create_token())


@cli.command("traces:cleanup", help="Delete loop-event trace rows older than the retention window")
def traces_cleanup(
    db_url: str | None = typer.Option(None, "--db-url", help="Database URL"),
    days: int | None = typer.Option(
        None,
        "--days",
        min=1,
        help="Retention window in days (defaults to the trace settings slice)",
    ),
) -> None:
    """Delete loop_events rows older than now - retention window (issue #114 T4).

    Mirrors token:create's convention (nested async runner, direct asyncpg
    connection). Only loop_events is touched — never sessions or messages.
    Safe on an empty database and idempotent; prints the deleted count.
    """
    import asyncio

    async def cleanup() -> None:
        from datetime import UTC, datetime, timedelta

        import asyncpg

        # DB URL + retention: explicit flags win; settings are only loaded
        # (and required) for whatever is not given explicitly.
        database_url = db_url
        retention_days = days
        if not database_url or retention_days is None:
            from cortex.config.loader import get_settings

            settings = get_settings()
            if not database_url:
                database_url = settings.database.database_url
            if retention_days is None:
                retention_days = settings.trace.retention_days

        # Same predicate as TraceRepository.delete_older_than (strictly older
        # than the cutoff), mirrored on the CLI's own connection so --db-url is
        # honored instead of going through the shared pool.
        cutoff = datetime.now(UTC) - timedelta(days=retention_days)
        conn = await asyncpg.connect(database_url)
        try:
            status = await conn.execute(
                "DELETE FROM loop_events WHERE created_at < $1", cutoff
            )
        finally:
            await conn.close()

        deleted = int(status.split()[-1])
        typer.echo(f"Deleted {deleted} expired loop event(s) (created_at < {cutoff.isoformat()}).")

    asyncio.run(cleanup())


@cli.command(
    "debug:cleanup",
    help="Delete expired hidden thread transcripts and debug events",
)
def debug_cleanup(
    db_url: str | None = typer.Option(None, "--db-url", help="Database URL"),
    days: int | None = typer.Option(
        None,
        "--days",
        min=1,
        help="Retention window in days for both tiers unless a specific flag is given",
    ),
    transcript_days: int | None = typer.Option(
        None,
        "--transcript-days",
        min=1,
        help="Hidden raw transcript retention window in days (defaults to the observability settings slice)",
    ),
    debug_days: int | None = typer.Option(
        None,
        "--debug-days",
        min=1,
        help="Debug event retention window in days (defaults to the observability settings slice)",
    ),
) -> None:
    """Delete expired hidden raw transcripts and debug events (Q8/Q9 tiers).

    Visible conversation turns (main/topic/legacy) and thread summaries are
    never touched. Safe on an empty database and idempotent; prints both
    deleted counts.
    """
    import asyncio

    async def cleanup() -> None:
        from datetime import UTC, datetime

        import asyncpg

        from cortex.observability import (
            PostgresRunRepository,
            RetentionPolicy,
            run_retention_cleanup,
        )
        from cortex.sessions import PostgresThreadRepository

        database_url = db_url
        transcript_days_value = transcript_days if transcript_days is not None else days
        debug_days_value = debug_days if debug_days is not None else days
        if (
            not database_url
            or transcript_days_value is None
            or debug_days_value is None
        ):
            from cortex.config.loader import get_settings

            settings = get_settings()
            if not database_url:
                database_url = settings.database.database_url
            if transcript_days_value is None:
                transcript_days_value = (
                    settings.observability.hidden_transcript_retention_days
                )
            if debug_days_value is None:
                debug_days_value = settings.observability.debug_event_retention_days

        now = datetime.now(UTC)
        conn = await asyncpg.connect(database_url)
        try:
            run_repository = PostgresRunRepository(
                session_factory=lambda: _connection(conn)
            )
            thread_repository = PostgresThreadRepository(
                session_factory=lambda: _connection(conn)
            )
            report = await run_retention_cleanup(
                debug_event_repository=run_repository,
                transcript_repository=thread_repository,
                now=now,
                policy=RetentionPolicy(
                    hidden_transcript_retention_days=transcript_days_value,
                    debug_event_retention_days=debug_days_value,
                ),
            )
        finally:
            await conn.close()

        typer.echo(
            f"Deleted {report.debug_events_deleted} expired debug event(s) "
            f"(created_at < {report.debug_cutoff.isoformat()})."
        )
        typer.echo(
            f"Deleted {report.transcript_messages_deleted} expired hidden transcript "
            f"message(s) (created_at < {report.transcript_cutoff.isoformat()})."
        )

    asyncio.run(cleanup())


@cli.command("rules:list", help="List the active learned rules")
def rules_list(db_url: str | None = typer.Option(None, "--db-url", help="Database URL")) -> None:
    """List the rules that may enter the context (staging + definitive).

    Goes through RuleService.list_active, so the sweep also applies expiry,
    promotion and demotion before printing.
    """
    import asyncio

    from cortex.rules.repository import PostgresRuleRepository
    from cortex.rules.service import RuleService

    async def run() -> None:
        import asyncpg

        conn = await asyncpg.connect(_database_url(db_url))
        try:
            service = RuleService(
                PostgresRuleRepository(session_factory=lambda: _connection(conn))
            )
            rules = await service.list_active()
        finally:
            await conn.close()

        if not rules:
            typer.echo("no rules")
            return
        for rule in rules:
            typer.echo(
                f"{rule.id}  {rule.state.value:<10}  {rule.confidence:.3f}  "
                f"{rule.condition} → {rule.action}"
            )

    asyncio.run(run())


@cli.command("rules:show", help="Show one learned rule with its recent uses")
def rules_show(
    rule_id: str = typer.Argument(..., help="Rule ID"),
    db_url: str | None = typer.Option(None, "--db-url", help="Database URL"),
) -> None:
    """Show a rule's fields, its last 10 uses, and what superseded it."""
    import asyncio

    from cortex.rules.repository import PostgresRuleRepository
    from cortex.rules.service import RuleService

    async def run() -> None:
        from uuid import UUID

        import asyncpg

        parsed = UUID(rule_id)
        conn = await asyncpg.connect(_database_url(db_url))
        try:
            repository = PostgresRuleRepository(session_factory=lambda: _connection(conn))
            service = RuleService(repository)
            rule = await service.get(parsed)
            if rule is None:
                typer.echo(f"rule not found: {rule_id}")
                raise typer.Exit(1)
            uses = await repository.list_uses(parsed)
            children = await service.list_children(parsed)
        finally:
            await conn.close()

        typer.echo(f"id: {rule.id}")
        typer.echo(f"state: {rule.state.value}")
        typer.echo(f"confidence: {rule.confidence:.3f}")
        typer.echo(f"origin: {rule.origin.value}")
        typer.echo(f"condition: {rule.condition}")
        typer.echo(f"action: {rule.action}")
        if rule.rationale:
            typer.echo(f"rationale: {rule.rationale}")
        typer.echo(f"created: {rule.created_at.isoformat()}")
        if rule.archived_at is not None:
            typer.echo(f"archived: {rule.archived_at.isoformat()}")
        if rule.superseded_by is not None:
            typer.echo(f"superseded by: {rule.superseded_by}")
        typer.echo("recent uses:")
        if not uses:
            typer.echo("  (none)")
        for use in uses[-10:]:
            typer.echo(
                f"  {use.occurred_at.isoformat()}  {use.outcome.value:<16}  {use.situation}"
            )
        # One section covers both directions of the history edge: a split
        # parent's children (parent_id) and a merge product's parents
        # (superseded_by).
        typer.echo("replaced:")
        if not children:
            typer.echo("  (none)")
        for child in children:
            typer.echo(f"  {child.id}  {child.state.value:<10}  {child.condition}")

    asyncio.run(run())


@cli.command("rules:archive", help="Archive a learned rule")
def rules_archive(
    rule_id: str = typer.Argument(..., help="Rule ID"),
    db_url: str | None = typer.Option(None, "--db-url", help="Database URL"),
) -> None:
    """Retire a rule. The user's explicit command prevails over the classifier."""
    import asyncio

    from cortex.rules.repository import PostgresRuleRepository
    from cortex.rules.service import RuleService

    async def run() -> None:
        from uuid import UUID

        import asyncpg

        parsed = UUID(rule_id)
        conn = await asyncpg.connect(_database_url(db_url))
        try:
            service = RuleService(
                PostgresRuleRepository(session_factory=lambda: _connection(conn))
            )
            archived = await service.archive(parsed)
            if archived is None:
                typer.echo(f"rule not found: {rule_id}")
                raise typer.Exit(1)
        finally:
            await conn.close()

        typer.echo(f"archived {archived.id} ({archived.state.value})")

    asyncio.run(run())


@cli.command("memory:backfill-embeddings", help="Backfill embeddings for facts that have none")
def memory_backfill_embeddings(
    db_url: str | None = typer.Option(None, "--db-url", help="Database URL"),
    batch_size: int = typer.Option(100, "--batch-size", min=1, help="Facts per batch"),
    reindex: bool = typer.Option(
        False, "--reindex", help="Rebuild idx_facts_embedding concurrently after the run"
    ),
) -> None:
    """Embed facts whose embedding is still NULL, then report the counts.

    Bounded keyset batches; a provider failure leaves that row null and counts
    it failed without aborting the run. The ivfflat index is built before bulk
    embedding, so a large backfill needs a concurrent ``REINDEX``
    (``--reindex`` does it, even after a run that updated nothing).
    """
    import asyncio

    from cortex.config.loader import get_settings
    from cortex.llm.factory import LLMClientFactory
    from cortex.memory.backfill import EmbeddingBackfillRunner
    from cortex.memory.repository import PostgresFactRepository

    async def run() -> None:
        import asyncpg

        settings = get_settings()
        conn = await asyncpg.connect(db_url or settings.database.database_url)
        try:
            repository = PostgresFactRepository(session_factory=lambda: _connection(conn))
            client = LLMClientFactory(settings.llm).create()
            stats = await EmbeddingBackfillRunner(
                repository, client, batch_size=batch_size
            ).run()
            if reindex:
                await conn.execute("REINDEX INDEX CONCURRENTLY idx_facts_embedding")
        finally:
            await conn.close()

        typer.echo(f"scanned {stats.scanned}, updated {stats.updated}, failed {stats.failed}")
        if reindex:
            typer.echo("reindexed idx_facts_embedding")
        elif stats.updated > 0:
            typer.echo(
                "run REINDEX INDEX CONCURRENTLY idx_facts_embedding after a large backfill"
            )

    asyncio.run(run())


@cli.command("backup:create", help="Create a database backup in the safety store")
def backup_create(
    db_url: str | None = typer.Option(None, "--db-url", help="Database URL"),
    out: Path | None = typer.Option(
        None, "--out", help="Store directory override (defaults to SAFETY_STORE_DIR)"
    ),
) -> None:
    """Take a custom-format dump, prune by retention, print path and size.

    The password travels in PGPASSWORD; the command line and output carry only
    the sanitized URL. A host ``pg_dump`` is preferred; the local compose
    Postgres is the fallback (ADR-0021).
    """
    import asyncio

    from cortex.config.loader import get_settings
    from cortex.safety.backup import BackupError, BackupService, PgClient

    settings = get_settings()
    service = BackupService(
        settings.safety,
        db_url or settings.database.database_url,
        store_dir=out,
        pg_client=PgClient(allow_docker_fallback=True),
    )

    try:
        backup = asyncio.run(service.create())
    except BackupError as exc:
        typer.echo(f"error: {exc}", err=True)
        raise typer.Exit(1) from exc

    typer.echo(f"backup: {backup.path}")
    typer.echo(f"size: {backup.size_bytes} bytes")


@cli.command("backup:restore", help="Restore a database backup")
def backup_restore(
    backup_id: str = typer.Argument(..., help="Backup id or explicit path"),
    db_url: str | None = typer.Option(None, "--db-url", help="Database URL"),
    yes: bool = typer.Option(False, "--yes", help="Skip the confirmation prompt"),
    force: bool = typer.Option(
        False, "--force", help="Restore even while the database is in use"
    ),
) -> None:
    """Restore a dump with ``--clean --if-exists`` after confirmation.

    Refuses while the target database has other connections unless ``--force``.
    The confirmation prints the sanitized URL, never the password.
    """
    import asyncio

    from cortex.config.loader import get_settings
    from cortex.safety.backup import (
        BackupError,
        BackupService,
        PgClient,
        sanitize_database_url,
    )

    settings = get_settings()
    database_url = db_url or settings.database.database_url
    service = BackupService(
        settings.safety,
        database_url,
        pg_client=PgClient(allow_docker_fallback=True),
    )

    try:
        backup_path = service.resolve(backup_id)
    except BackupError as exc:
        typer.echo(f"error: {exc}", err=True)
        raise typer.Exit(1) from exc

    if not yes:
        typer.confirm(
            f"Restore {backup_path} into {sanitize_database_url(database_url)}? "
            "This overwrites the database.",
            abort=True,
        )

    try:
        restored = asyncio.run(service.restore(str(backup_path), force=force))
    except BackupError as exc:
        typer.echo(f"error: {exc}", err=True)
        raise typer.Exit(1) from exc

    typer.echo(f"restored: {restored.path}")


@cli.command("undo", help="Undo the last file overwrite or a journal entry")
def undo(
    target: str = typer.Argument("last", help="'last' or a journal id"),
) -> None:
    """Restore a snapshot and append an undo marker to the journal.

    No confirmation: undo is itself the explicit user action. A failed undo
    prints the recorded ``undo_recipe`` and exits non-zero.
    """
    from cortex.config.loader import load_safety_settings
    from cortex.safety.journal import SafetyStore, UndoError

    settings = load_safety_settings()
    store = SafetyStore(settings)

    try:
        result = store.undo(target)
    except UndoError as exc:
        typer.echo(f"error: {exc}", err=True)
        raise typer.Exit(1) from exc

    typer.echo(f"restored: {result.target}")
    typer.echo(f"snapshot: {result.snapshot}")


@cli.command("version", help="Show Cortex version")
def version() -> None:
    """Show the installed Cortex version."""
    from cortex.config.loader import get_settings

    settings = get_settings()
    typer.echo(f"Cortex v{settings.version}")


if __name__ == "__main__":
    cli()
