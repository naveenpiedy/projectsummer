"""Changes to existing tables, applied in order to bring a library up to date.

`schema.sql` describes the schema as it is now, and a new library is made
straight from it. An existing library cannot be: every statement there is
CREATE ... IF NOT EXISTS, so a table that already exists keeps its old
columns. A migration is how a change to an existing table reaches it --
adding, renaming, dropping or retyping a column.

How to change a table:

1. Change its definition in `schema.sql`, so new libraries get it, and add
   or change its `COMMENT ON` descriptions there.
2. Add a :class:`Migration` at the end of :data:`MIGRATIONS`, numbered one
   past the last, whose statements turn the old table into the new one.
3. The next time a writable `summer` command or the MCP server opens a
   library, it applies whatever it has not yet had, each migration in a
   transaction of its own, then re-applies `schema.sql` for the
   descriptions, views and any new tables.

A new table needs no migration: `schema.sql` creates it in an existing
library on its own. A migration only has to bring old data into the new
shape. Preserve existing data and test upgrades on a copy.

Never edit a migration once it has been committed: a library that has
already had it will not have it again.
"""

from __future__ import annotations

from dataclasses import dataclass

#: The version of the schema as it stood before migrations existed. Every
#: library made until then is at this version, and needs every migration.
BASELINE = 2


@dataclass(frozen=True, slots=True)
class Migration:
    """One step from a version of the schema to the next."""

    #: The version this migration brings a library to.
    version: int
    #: What it changes and why, for the error message if it fails.
    description: str
    #: The statements to run, in order, in one transaction.
    statements: tuple[str, ...]


#: Every migration, oldest first. Append; never edit or reorder.
MIGRATIONS: tuple[Migration, ...] = ()


def latest() -> int:
    """The version a library is at once it has had every migration."""
    return MIGRATIONS[-1].version if MIGRATIONS else BASELINE


def pending(current: int) -> list[Migration]:
    """The migrations a library at version `current` has not had yet."""
    return [migration for migration in MIGRATIONS if migration.version > current]


def check(migrations: tuple[Migration, ...] = MIGRATIONS) -> None:
    """Refuse a list of migrations that is not numbered one after another.

    Raises:
        ValueError: If a version is skipped, repeated or out of order, or a
            migration has nothing to do.
    """
    expected = BASELINE + 1
    for migration in migrations:
        if migration.version != expected:
            raise ValueError(
                f"Migration {migration.version} ({migration.description}) should be "
                f"numbered {expected}: migrations go one after another from {BASELINE + 1}."
            )
        if not migration.statements:
            raise ValueError(f"Migration {migration.version} has no statements.")
        expected += 1
