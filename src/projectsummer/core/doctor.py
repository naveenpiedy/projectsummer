"""Inspect a Summer installation without creating, migrating or modifying a library."""

from __future__ import annotations

import os
from contextlib import nullcontext
from importlib.util import find_spec
from pathlib import Path

import duckdb
import requests

from projectsummer import __version__, config
from projectsummer.core import db, registry, resolve
from projectsummer.core.enrich import TMDBClient, pending_ids
from projectsummer.core.errors import LetterboxdError
from projectsummer.core.results import Result


class Check(Result):
    """One diagnostic and, where needed, the next step."""

    area: str
    """Component checked."""
    status: str
    """One of ok, warn or fail."""
    detail: str
    """What was found and how to proceed."""


class Diagnosis(Result):
    """Checks that can be shared without disclosing credentials."""

    checks: list[Check]
    """Local setup, dependencies and progress through import and enrichment."""

    @property
    def exit_code(self) -> int:
        return int(any(check.status == "fail" for check in self.checks))


def _library(path: Path) -> list[Check]:
    active = db.database_path()
    if active is None and not path.is_file():
        return [Check(area="library", status="warn", detail="No library yet. Run summer setup EXPORT.zip.")]
    try:
        if active is not None and active != path:
            return [Check(area="library", status="fail", detail="Close the other library before checking this one.")]
        session = nullcontext(db.get_connection()) if active else db.session(path, read_only=True, external_access=False)
        with session as conn:
            pending = len(resolve.unresolved_uris())
            checks = [Check(area="library", status="ok", detail=f"Schema {db.schema_version(conn)}.")]
            if db.library_state() == "empty":
                checks.append(Check(area="import", status="warn", detail="Run summer setup EXPORT.zip."))
            if pending:
                checks.append(Check(area="resolution", status="warn",
                                    detail=f"{pending} unresolved films. Run summer resolve."))
            if pending_ids() or db.library_state() == "staged":
                checks.append(Check(area="metadata", status="warn", detail="Run summer enrich."))
            return checks
    except (LetterboxdError, duckdb.Error, OSError):
        return [Check(area="library", status="fail",
                      detail="Cannot read the library. Check --db, close other writers and check the schema version.")]


def diagnose(
    database: Path | None = None, *, online: bool = False, output: Path | None = None
) -> Diagnosis:
    """Online authentication is an explicit CLI option and never an MCP operation."""
    path = database or db.database_path() or config.db_path()
    checks = [Check(area="versions", status="ok", detail=f"Summer {__version__}, DuckDB {duckdb.__version__}")]
    checks.extend(_library(path))
    folder = output or config.output_dir(path)
    existing = next((p for p in (folder, *folder.parents) if p.exists()), None)
    writable = existing is not None and existing.is_dir() and os.access(existing, os.W_OK)
    checks.append(Check(area="output", status="ok" if writable else "fail",
                        detail="Output location is writable." if writable else "Check output folder permissions."))
    token = config.tmdb_token()
    if not token:
        checks.append(Check(area="TMDB", status="warn", detail="Set TMDB_API_KEY to enable enrichment."))
    elif online:
        try:
            with requests.Session() as session:
                client = TMDBClient(token, session=session)
                client.check_token()
        except (requests.RequestException, LetterboxdError, ValueError):
            checks.append(Check(area="TMDB", status="fail", detail="Check the network and TMDB_API_KEY."))
        else:
            checks.append(Check(area="TMDB", status="ok", detail="TMDB accepted the token."))
    else:
        checks.append(Check(area="TMDB", status="ok", detail="Token configured. Use --online to verify."))
    mcp = find_spec("fastmcp") is not None
    checks.append(Check(area="MCP", status="ok" if mcp else "warn",
                        detail="FastMCP installed." if mcp else "Install projectsummer[mcp] to use summer-mcp."))
    failures = len(registry.load_failures())
    checks.append(Check(area="plugins", status="warn" if failures else "ok",
                        detail=f"{failures} plugin load failures." if failures else "Plugins loaded."))
    return Diagnosis(checks=checks)
