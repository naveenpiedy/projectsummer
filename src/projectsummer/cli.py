"""Command-line interface, generated from the plugin registry.

No command is written by hand. Every registered plugin becomes a subcommand
whose options, types and help text come from its signature and docstring, so
adding a feature to the registry adds it to the CLI.

What this module contributes on top of the raw function is presentation:
turning a returned value into a table or JSON, mapping domain errors onto exit
codes, and grouping commands by category.
"""

from __future__ import annotations

import inspect
import json
import sys
import threading
import typing
from contextlib import contextmanager
from datetime import date, datetime
from pathlib import Path
from typing import Annotated, Any

import typer
from pydantic import BaseModel
from rich.cells import cell_len
from rich.console import Console
from rich.markup import escape
from rich.progress import (
    BarColumn,
    MofNCompleteColumn,
    Progress,
    SpinnerColumn,
    TextColumn,
    TimeElapsedColumn,
    TimeRemainingColumn,
)
from rich.table import Table
from rich.text import Text

from projectsummer import __version__
from projectsummer.core import asking, db, registry
from projectsummer.core import progress as progress_api
from projectsummer.core.errors import LetterboxdError, MissingArgumentError, NoDatabaseError
from projectsummer.core.registry import Plugin

#: Parameter name used internally for the --json flag. Underscore-prefixed so
#: it cannot collide with a plugin's own parameter.
_JSON_FLAG = "_json_output"

console = Console()
err_console = Console(stderr=True)


# ----------------------------------------------------------------- app

def build_app() -> typer.Typer:
    """Construct the Typer app, one command per registered plugin."""
    app = typer.Typer(
        name="summer",
        help="Query and explore your Letterboxd library.",
        no_args_is_help=True,
    )
    app.callback()(_root)

    for item in registry.discover().values():
        app.command(
            name=item.name.replace("_", "-"),
            help=item.help_text,
            rich_help_panel=item.category.capitalize(),
        )(_build_command(item))

    # The registry records broken plugin files rather than raising, so that one
    # of them cannot stop the tool from starting. Say so, or they vanish.
    for failure in registry.load_failures():
        err_console.print(f"[yellow]Skipped plugin[/yellow] {escape(str(failure))}")

    return app


def _show_version(value: bool) -> None:
    """Print the version and stop, before any library is opened."""
    if value:
        console.print(f"summer {__version__}", highlight=False)
        raise typer.Exit()


def _root(
    ctx: typer.Context,
    database: Annotated[
        Path | None,
        typer.Option(
            "--db",
            metavar="PATH",
            help="Database file to use. Defaults to your per-user data directory.",
        ),
    ] = None,
    version: Annotated[
        bool,
        typer.Option(
            "--version",
            help="Show Summer's version and exit.",
            is_eager=True,
            callback=_show_version,
        ),
    ] = False,
) -> None:
    """Query and explore your Letterboxd library."""
    if ctx.invoked_subcommand == "doctor":
        # Opening a writable connection here could create or upgrade the file.
        ctx.obj = database
        return
    if database is None:
        return

    if not database.exists() and not _may_create(ctx.invoked_subcommand):
        # A path given explicitly and not found is far more likely to be a
        # typo than an intention. Creating it silently means the next command
        # reports an empty library instead of a wrong path.
        raise _fail(
            NoDatabaseError(
                f"No database at {database}. Import an export to create one:"
                f" summer --db {database} ingest <your-export.zip>"
            )
        ) from None

    try:
        db.get_connection(database)
    except LetterboxdError as exc:
        # Opening the database can fail for expected reasons -- a schema
        # this version cannot read, for one. The command wrapper below
        # never sees those, because they happen before it runs.
        raise _fail(exc) from None


#: Commands in this category may bring a database into existence. Everything
#: else expects one to be there already.
_BOOTSTRAP_CATEGORY = "library"


def _may_create(command_name: str | None) -> bool:
    """Is the command about to run one that legitimately creates a database?"""
    if command_name is None:
        return True  # --help, completion, and other non-commands
    try:
        item = registry.get(command_name.replace("-", "_"))
    except KeyError:
        return True
    return item.category == _BOOTSTRAP_CATEGORY


def _fail(exc: LetterboxdError) -> typer.Exit:
    """Report an expected failure as a message, and exit non-zero."""
    err_console.print(f"[red]{escape(str(exc))}[/red]")
    return typer.Exit(code=1)


# ------------------------------------------------------- command building

def _build_command(item: Plugin):
    """Wrap a plugin in a Typer-compatible command.

    Typer reads `inspect.signature`, so the wrapper advertises a synthesised
    signature: the plugin's own parameters re-annotated as CLI arguments and
    options, plus a `--json` flag. The plugin itself is untouched.
    """
    signature = item.signature
    parameters = [
        _as_cli_parameter(parameter, item.param_help.get(name, ""))
        for name, parameter in signature.parameters.items()
    ]
    parameters.append(
        inspect.Parameter(
            _JSON_FLAG,
            inspect.Parameter.KEYWORD_ONLY,
            default=False,
            annotation=Annotated[
                bool,
                typer.Option("--json", help="Emit raw JSON instead of a table."),
            ],
        )
    )

    if item.name == "doctor":
        # Keep the network option out of the read-only MCP tool schema.
        parameters.extend([
            inspect.Parameter("_context", inspect.Parameter.KEYWORD_ONLY, annotation=typer.Context),
            inspect.Parameter("online", inspect.Parameter.KEYWORD_ONLY, default=False,
                              annotation=Annotated[bool, typer.Option("--online", help="Verify the TMDB token.")]),
        ])

    def command(**kwargs: Any) -> None:
        as_json = kwargs.pop(_JSON_FLAG, False)
        asked: set[str] = set()
        while True:
            try:
                # JSON output must stay machine-readable, so nothing is drawn then.
                reporter = None if as_json else TerminalProgress()
                # Questions go to stderr under --json, keeping stdout parseable.
                asker = TerminalAsker(err_console if as_json else console) if _can_ask() else None
                with progress_api.reporting_to(reporter), asking.answering_with(asker):
                    if item.name == "doctor":
                        from projectsummer.core.doctor import diagnose

                        result = diagnose(kwargs["_context"].obj, online=kwargs["online"])
                    else:
                        result = item.func(**kwargs)
                break
            except MissingArgumentError as exc:
                # Asked once per argument, so a plugin that keeps refusing an
                # answer ends in its message rather than a loop.
                if exc.argument in asked or not _can_ask():
                    raise _fail(exc) from None
                asked.add(exc.argument)
                kwargs[exc.argument] = typer.prompt(
                    exc.question, type=_prompt_type(signature, exc.argument), err=True
                )
            except LetterboxdError as exc:
                # Expected outcomes, not crashes: a clear message beats a traceback.
                raise _fail(exc) from None
        _render(result, as_json=as_json)

        if code := getattr(result, "exit_code", 0):
            raise typer.Exit(code=code)

        if item.serves:
            # Whatever this started dies with the process, so hold it open.
            _serve_until_interrupted()

    command.__name__ = item.name
    command.__doc__ = item.help_text
    command.__signature__ = signature.replace(
        parameters=parameters, return_annotation=inspect.Signature.empty
    )
    return command


def _can_ask() -> bool:
    """Whether someone is at a terminal to answer a question."""
    return sys.stdin.isatty()


def _prompt_type(signature: inspect.Signature, name: str) -> Any:
    """The type to convert an answer to: the parameter's, without its None."""
    annotation = signature.parameters[name].annotation
    concrete = [arg for arg in typing.get_args(annotation) if arg is not type(None)]
    if len(concrete) == 1:
        return concrete[0]
    return annotation if isinstance(annotation, type) else str


def _as_cli_parameter(parameter: inspect.Parameter, help_text: str) -> inspect.Parameter:
    """Re-annotate a plugin parameter as a CLI argument or option.

    A parameter with no default is required, so it becomes a positional
    argument. Anything with a default becomes a keyword-only `--option`, which
    keeps callers from depending on parameter order.
    """
    if parameter.default is inspect.Parameter.empty:
        return parameter.replace(
            annotation=Annotated[parameter.annotation, typer.Argument(help=help_text)]
        )
    return parameter.replace(
        kind=inspect.Parameter.KEYWORD_ONLY,
        annotation=Annotated[parameter.annotation, typer.Option(help=help_text)],
    )


class TerminalProgress:
    """Draws a progress bar for work a plugin reports.

    Only installed by this module. A plugin calls `progress.track` and knows
    nothing about bars, so the same function is silent over MCP or in a test.
    """

    @contextmanager
    def task(self, description: str, total: int):
        with Progress(
            SpinnerColumn(),
            TextColumn("[progress.description]{task.description}"),
            BarColumn(),
            MofNCompleteColumn(),
            TimeElapsedColumn(),
            TextColumn("eta"),
            TimeRemainingColumn(),
            console=console,
            # Redirected output should stay clean; a bar redrawing itself into
            # a pipe or a log file is noise rather than information.
            disable=not console.is_terminal,
            transient=True,
        ) as bar:
            task_id = bar.add_task(description, total=total)
            yield lambda: bar.advance(task_id)

    def note(self, message: str) -> None:
        if console.is_terminal:
            console.print(f"[dim]{message}...[/dim]")


class TerminalAsker:
    """Answers a plugin's questions with single keypresses.

    Only installed by this module, and only when someone is at the terminal.
    """

    def __init__(self, output: Console):
        self._output = output

    def tell(self, message: str) -> None:
        self._output.print()
        self._output.print(f"[bold magenta]{escape(message)}[/bold magenta]")

    def choose(self, question: str, options: dict[str, str]) -> str:
        self._output.print()
        self._output.print(f"[bold]{escape(question)}[/bold]")
        for key, label in options.items():
            self._output.print(f"  [cyan]{escape(key)}[/cyan]  {escape(label)}")
        while True:
            key = typer.getchar()
            if not key:
                # No more input, as when stdin runs dry: stop rather than spin.
                raise typer.Abort()
            if key in options:
                self._output.print(f"[dim]> {escape(key)}[/dim]")
                return key


# ------------------------------------------------------------- rendering

def _render(result: Any, *, as_json: bool) -> None:
    """Print whatever a plugin returned."""
    if result is None:
        return

    if isinstance(result, BaseModel):
        if as_json:
            # Pydantic's own serialisation, so the CLI's JSON is exactly what
            # the output schema describes.
            console.print_json(result.model_dump_json())
            return
        result = result.model_dump()

    if as_json:
        console.print_json(json.dumps(result, default=_json_fallback))
        return

    if isinstance(result, dict):
        _render_mapping(result)
    elif _is_row_list(result):
        _render_rows(result)
    else:
        console.print(escape(str(result)))


def _render_mapping(result: dict[str, Any], title: str | None = None) -> None:
    """Render a result: plain fields as a record, lists of rows as tables, and
    nested sections in turn, each under its own title."""
    tables = {key: value for key, value in result.items() if _is_row_list(value)}
    sections = {key: value for key, value in result.items() if isinstance(value, dict)}
    fields = {
        key: value for key, value in result.items() if key not in tables and key not in sections
    }

    if title:
        console.print(f"\n[bold]{title}[/bold]")
    if fields:
        _render_record(fields)
    titled = bool(fields or sections) or len(tables) > 1
    for key, rows in tables.items():
        _render_rows(rows, title=_humanise(key) if titled else None)
    for key, section in sections.items():
        _render_mapping(section, title=_humanise(key))


def _is_row_list(result: Any) -> bool:
    return (
        isinstance(result, list)
        and bool(result)
        and all(isinstance(row, dict) for row in result)
    )


def _render_record(record: dict[str, Any]) -> None:
    """Render a single result as a field/value table."""
    table = Table(show_header=False, box=None, padding=(0, 2, 0, 0))
    table.add_column(style="bold cyan")
    table.add_column(overflow="fold")
    for key, value in record.items():
        table.add_row(_humanise(key), _format(value))
    console.print(table)


#: A cell longer than this may wrap onto more lines rather than claim the
#: width, so one long description or title cannot by itself force a table
#: into the expanded layout.
_FOLDED_CELL = 40


def _render_rows(rows: list[dict[str, Any]], title: str | None = None) -> None:
    """Render a list of results as a table, one row each.

    A table with more columns than the terminal has room for would squeeze
    every column to a few characters, one word a line, and be unreadable.
    Such rows are shown one after another instead, each as its own list of
    fields, as `psql`'s expanded display does. A table that fits only once
    squeezed is squeezed here rather than by rich, which would cut through
    a file name sooner than wrap the column beside it between words.
    """
    headers = [_humanise(key) for key in rows[0]]
    cells = [[_format(value) for value in row.values()] for row in rows]
    room = console.width - 3 * len(headers) - 1  # a space either side, and a border
    least = _column_widths(headers, cells, longest_word=True)
    if sum(least) > room:
        _render_rows_expanded(headers, cells, title)
    else:
        widths = _squeeze(_column_widths(headers, cells, longest_word=False), least, room)
        table = Table(header_style="bold cyan", title=title)
        for header, width in zip(headers, widths, strict=True):
            table.add_column(header, overflow="fold", width=width)
        for row in cells:
            table.add_row(*row)
        console.print(table)
    console.print(f"[dim]{len(rows)} row{'s' if len(rows) != 1 else ''}[/dim]")


def _column_widths(headers: list[str], cells: list[list[str]], *, longest_word: bool) -> list[int]:
    """Each column's widest cell, or, with `longest_word`, its longest word.

    A cell may wrap between words and stay readable; it stops reading well
    once a single word has to be cut, so the longest word, up to
    `_FOLDED_CELL`, is as narrow as a column should go.
    """
    widths = [0] * len(headers)
    for row in [headers, *cells]:
        for n, cell in enumerate(row):
            plain = Text.from_markup(cell).plain
            if longest_word:
                width = min(max((cell_len(word) for word in plain.split()), default=0), _FOLDED_CELL)
            else:
                width = max((cell_len(line) for line in plain.splitlines()), default=0)
            widths[n] = max(widths[n], width)
    return widths


def _squeeze(widths: list[int], least: list[int], room: int) -> list[int]:
    """Narrow the widest columns, never below `least`, until they fit `room`."""
    widths = list(widths)
    while sum(widths) > room:
        n = max(
            (i for i in range(len(widths)) if widths[i] > least[i]),
            key=lambda i: widths[i],
        )
        widths[n] -= 1
    return widths


def _render_rows_expanded(headers: list[str], cells: list[list[str]], title: str | None) -> None:
    """Render rows one after another, each as a field/value list."""
    if title:
        console.print(f"[bold]{title}[/bold]")
    for n, row in enumerate(cells, start=1):
        console.print(f"[dim]-- {n} --[/dim]")
        table = Table(show_header=False, box=None, padding=(0, 2, 0, 0))
        table.add_column(style="bold cyan")
        table.add_column(overflow="fold")
        for header, cell in zip(headers, row, strict=True):
            table.add_row(header, cell)
        console.print(table)


def _humanise(key: str) -> str:
    return escape(key.replace("_", " ").capitalize())


def _format(value: Any) -> str:
    """Format a cell. LIST columns arrive as real Python lists."""
    if value is None:
        return "[dim]-[/dim]"
    if isinstance(value, bool):
        return "yes" if value else "no"
    if isinstance(value, (list, tuple)):
        # An empty list is absence, and should read like one.
        return ", ".join(_format(item) for item in value) if value else "[dim]-[/dim]"
    if isinstance(value, dict) and value:
        # A small record inside a cell, such as a breakdown's name and count:
        # its first value names it, and the rest qualify it.
        first, *rest = (_format(item) for item in value.values())
        return f"{first} ({', '.join(rest)})" if rest else first
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    return escape(str(value))


def _serve_until_interrupted() -> None:
    """Block until Ctrl+C, keeping a server started by a plugin alive."""
    console.print("[dim]Serving. Press Ctrl+C to stop.[/dim]")
    try:
        threading.Event().wait()
    except KeyboardInterrupt:
        console.print("[dim]Stopped.[/dim]")


def _json_fallback(value: Any) -> str:
    """Make dates and anything else exotic JSON-serialisable."""
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    return str(value)


def main() -> None:
    """Console-script entry point."""
    try:
        build_app()()
    except LetterboxdError as exc:
        # Backstop for anything raised while the app is being built, before
        # any command or callback could have caught it.
        err_console.print(f"[red]{escape(str(exc))}[/red]")
        raise SystemExit(1) from None


if __name__ == "__main__":
    main()
