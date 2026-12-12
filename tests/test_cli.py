"""The CLI is generated, so these tests check the generation, not the feature.

What matters here is that a plugin's signature and docstring survive the trip
into Typer: correct option names, help text, type coercion, and errors that
surface as messages rather than tracebacks.
"""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path

import pytest
from typer.testing import CliRunner

from projectsummer.cli import _format, build_app, err_console
from projectsummer.core import registry
from projectsummer.core.results import Result

# Rich wraps help text to the terminal width, which would make assertions
# depend on the size of whatever terminal the suite happens to run in.
runner = CliRunner(env={"COLUMNS": "200"})


@pytest.fixture
def app():
    return build_app()


def output_of(result) -> str:
    """Combined stdout and stderr, across click versions that split them."""
    text = result.output or ""
    try:
        text += result.stderr or ""
    except (ValueError, AttributeError):
        pass
    return text


def flat(text: str) -> str:
    """Collapse whitespace so assertions do not depend on the terminal width.

    Rich wraps to the console width, which can split a phrase like
    "not a directory" across two lines. Only the words matter here.
    """
    return " ".join(text.split())


# --------------------------------------------------------------- generation

def test_plugin_becomes_a_kebab_case_command(app):
    result = runner.invoke(app, ["--help"])
    assert result.exit_code == 0
    assert "random-watchlist-pick" in result.output


def test_commands_are_grouped_by_category(app):
    result = runner.invoke(app, ["--help"])
    assert "Discovery" in result.output


def test_parameters_become_options_not_positionals(app):
    result = runner.invoke(app, ["random-watchlist-pick", "--help"])
    assert "--genre" in result.output
    assert "--max-runtime" in result.output  # underscores become dashes


def test_option_help_comes_from_the_docstring(app):
    result = runner.invoke(app, ["random-watchlist-pick", "--help"])
    assert "Case-insensitive" in flat(result.output)
    assert "at or under this many minutes" in flat(result.output)


def test_command_help_omits_the_args_section(app):
    result = runner.invoke(app, ["random-watchlist-pick", "--help"])
    # The prose survives...
    assert "still unwatched" in flat(result.output)
    # ...but the raw docstring sections do not; Typer renders options itself.
    assert "Raises:" not in result.output


def test_json_flag_is_added_to_every_command(app):
    result = runner.invoke(app, ["random-watchlist-pick", "--help"])
    assert "--json" in result.output


# ------------------------------------------------------------------ running

def test_runs_the_plugin_and_prints_a_result(app, conn):
    result = runner.invoke(app, ["random-watchlist-pick", "--genre", "horror", "--seed", "7"])
    assert result.exit_code == 0
    assert "Title" in result.output


def test_json_output_is_valid_and_keeps_list_columns(app, conn):
    result = runner.invoke(
        app, ["random-watchlist-pick", "--genre", "horror", "--json"]
    )
    assert result.exit_code == 0
    payload = json.loads(result.output)
    assert isinstance(payload["genres"], list)
    assert "Horror" in payload["genres"]


def test_type_hints_drive_coercion(app, conn):
    result = runner.invoke(app, ["random-watchlist-pick", "--max-runtime", "120"])
    assert result.exit_code == 0

    bad = runner.invoke(app, ["random-watchlist-pick", "--max-runtime", "abc"])
    assert bad.exit_code == 2
    # Typer words the reason differently between versions, so only its prefix,
    # which names the option at fault, is checked.
    assert "Invalid value for '--max-runtime'" in flat(output_of(bad))


# ------------------------------------------------------------------- errors

def test_no_match_exits_nonzero_without_a_traceback(app, conn):
    result = runner.invoke(
        app, ["random-watchlist-pick", "--genre", "documentary", "--max-runtime", "90"]
    )
    assert result.exit_code == 1
    assert "documentary" in flat(output_of(result))
    assert "Traceback" not in output_of(result)


def test_empty_database_reports_the_real_problem(app, empty_conn):
    result = runner.invoke(app, ["random-watchlist-pick"])
    assert result.exit_code == 1
    assert "import a letterboxd export" in flat(output_of(result)).lower()


def test_bare_invocation_shows_help(app):
    result = runner.invoke(app, [])
    assert "Usage" in result.output


# ------------------------------------- generated commands with required args
#
# Until ingestion existed, every plugin parameter had a default, so the
# argument path through _as_cli_parameter was never exercised.

def test_a_required_parameter_becomes_a_positional_argument(app):
    result = runner.invoke(app, ["ingest", "--help"])
    assert result.exit_code == 0
    assert "Arguments" in result.output
    assert "export_path" in result.output
    assert "required" in result.output
    assert "--export-path" not in result.output  # required means positional


def test_a_required_argument_takes_its_help_from_the_docstring(app):
    result = runner.invoke(app, ["ingest", "--help"])
    assert "Your export .zip" in flat(result.output)


def test_a_path_annotation_reaches_the_help_as_a_path_type(app):
    result = runner.invoke(app, ["ingest", "--help"])
    assert "<path>" in result.output


def test_a_missing_required_argument_is_an_error(app, empty_conn):
    result = runner.invoke(app, ["ingest"])
    assert result.exit_code == 2
    assert "export_path" in output_of(result)


def test_ingest_appears_under_its_own_category(app):
    result = runner.invoke(app, ["--help"])
    assert "Library" in result.output
    assert "ingest" in result.output


def test_ingest_runs_through_the_cli_and_reports_counts(app, empty_conn, export):
    result = runner.invoke(app, ["ingest", str(export)])
    assert result.exit_code == 0
    assert "Films" in result.output
    assert "4" in result.output


def test_ingest_json_output_is_machine_readable(app, empty_conn, export):
    result = runner.invoke(app, ["ingest", str(export), "--json"])
    assert result.exit_code == 0

    payload = json.loads(result.output)
    assert payload["films"] == 4
    assert payload["diary_entries"] == 3
    assert payload["profile"] == "someone"
    assert isinstance(payload["skipped"], list)


def test_a_bad_export_path_is_a_message_not_a_traceback(app, empty_conn, tmp_path):
    result = runner.invoke(app, ["ingest", str(tmp_path / "nowhere")])
    assert result.exit_code == 1
    assert "Traceback" not in output_of(result)
    assert "not a directory" in flat(output_of(result))


def test_path_arguments_are_converted_from_their_type_hint(app, empty_conn, export):
    """The plugin is annotated `export_dir: Path`; Typer must honour that."""
    from projectsummer.core import registry

    parameter = registry.get("ingest").signature.parameters["export_path"]
    assert parameter.annotation is Path
    assert runner.invoke(app, ["ingest", str(export)]).exit_code == 0


# ------------------------------------------------- broken plugins are visible

def test_a_skipped_plugin_is_reported_to_the_user(tmp_path, monkeypatch):
    """A file that cannot import must be announced, not silently dropped."""
    (tmp_path / "broken.py").write_text("not valid python\n", encoding="utf-8")
    monkeypatch.setenv("LETTERBOXD_PLUGIN_PATH", str(tmp_path))

    with err_console.capture() as captured:
        built = build_app()

    assert "Skipped plugin" in flat(captured.get())
    assert "broken.py" in flat(captured.get())
    # ...and the app is still usable.
    assert runner.invoke(built, ["--help"]).exit_code == 0


def test_a_working_plugin_beside_a_broken_one_still_reaches_the_cli(tmp_path, monkeypatch):
    (tmp_path / "broken.py").write_text("not valid python\n", encoding="utf-8")
    (tmp_path / "good.py").write_text(
        "from projectsummer.core.registry import plugin\n"
        "from projectsummer.core.results import Result\n"
        "\n"
        "class Greeting(Result):\n"
        "    '''A greeting.'''\n"
        "    text: str\n"
        "\n"
        "@plugin(category='contrib')\n"
        "def greet(name: str = 'world') -> Greeting:\n"
        "    '''Say hello.'''\n"
        "    return Greeting(text=f'hello {name}')\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("LETTERBOXD_PLUGIN_PATH", str(tmp_path))

    built = build_app()
    result = runner.invoke(built, ["greet", "--name", "there"])
    assert result.exit_code == 0
    assert "hello there" in flat(result.output)


# -------------------------------------------------------------- cell rendering

def test_none_and_empty_list_both_read_as_absent():
    assert _format(None) == _format([])


def test_lists_render_comma_separated():
    assert _format(["Horror", "Mystery"]) == "Horror, Mystery"


def test_booleans_read_as_words():
    assert _format(True) == "yes"
    assert _format(False) == "no"


def test_dates_render_iso():
    assert _format(date(2024, 1, 10)) == "2024-01-10"


# --------------------------------------------------- square brackets in text

# Rich reads [...] in anything it prints as styling markup. Reviews, titles
# and list descriptions are free text, and a query names its own columns, so
# all of them can contain brackets: unescaped, "[b]" disappears from the
# output and "[/]" ends the command in a MarkupError.

def test_bracketed_text_survives_rendering():
    assert _format("the [b] scene ruined it") == r"the \[b] scene ruined it"


def test_a_stray_closing_tag_renders_rather_than_raising():
    from projectsummer import cli

    with cli.console.capture() as captured:
        cli._render([{"review": "3/5 [/] meh"}], as_json=False)

    assert "3/5 [/] meh" in captured.get()


def test_a_column_name_can_contain_brackets():
    """A query aliases its own columns, and they become table headers."""
    from projectsummer import cli

    with cli.console.capture() as captured:
        cli._render([{"[/]": "v"}], as_json=False)

    assert "[/]" in captured.get()


def test_an_error_message_quoting_brackets_is_still_a_message():
    """`summer list-builder --director "[/]"` reaches _fail with that text."""
    from projectsummer import cli
    from projectsummer.core.errors import NoResultError

    with err_console.capture() as captured:
        cli._fail(NoResultError("No director named '[/]' in your library."))

    assert "No director named '[/]' in your library." in captured.get()


def test_json_output_is_not_escaped():
    """Escaping is for the terminal; JSON must stay exactly what the schema says."""
    from projectsummer import cli

    with cli.console.capture() as captured:
        cli._render([{"review": "the [b] scene"}], as_json=True)

    assert json.loads(captured.get()) == [{"review": "the [b] scene"}]


# ------------------------------------------------------------ model results

class _Row(Result):
    """A row."""

    slug: str
    films: int


class _Report(Result):
    """A report with a plain field and a table."""

    state: str
    lists: list[_Row]


_REPORT = _Report(state="ready", lists=[_Row(slug="favourites", films=2)])


def test_a_model_renders_its_fields_and_its_rows_as_a_table():
    from projectsummer import cli

    with cli.console.capture() as captured:
        cli._render(_REPORT, as_json=False)
    shown = captured.get()

    assert "ready" in shown
    assert "favourites" in shown
    assert "Slug" in shown  # a table header, not a stringified dict
    assert "{'slug'" not in shown


def test_a_model_as_json_is_exactly_its_schema_serialisation():
    from projectsummer import cli

    with cli.console.capture() as captured:
        cli._render(_REPORT, as_json=True)

    assert json.loads(captured.get()) == json.loads(_REPORT.model_dump_json())


def test_an_unreadable_schema_is_a_message_not_a_traceback(tmp_path):
    """Raised in the --db callback, which the command wrapper never reaches."""
    import duckdb

    from projectsummer.core import db as db_module

    stale = tmp_path / "old.duckdb"
    raw = duckdb.connect(str(stale))
    raw.execute("CREATE TABLE films (tmdb_id BIGINT PRIMARY KEY)")
    raw.close()

    db_module.close_connection()
    try:
        result = runner.invoke(build_app(), ["--db", str(stale), "random-watchlist-pick"])
    finally:
        db_module.close_connection()

    assert result.exit_code == 1
    assert "Traceback" not in output_of(result)
    assert "schema version" in flat(output_of(result))


# ------------------------------------------------ an explicit --db must exist

def test_a_nonexistent_db_path_is_refused_for_a_read_command(tmp_path):
    """An explicit path that is not there is far likelier a typo than intent."""
    from projectsummer.core import db as db_module

    missing = tmp_path / "typo.duckdb"
    db_module.close_connection()
    try:
        result = runner.invoke(build_app(), ["--db", str(missing), "overview"])
    finally:
        db_module.close_connection()

    assert result.exit_code == 1
    assert "No database at" in flat(output_of(result))
    assert not missing.exists(), "a typo must not leave a database behind"


def test_a_nonexistent_db_path_is_allowed_for_ingest(tmp_path, export):
    """Ingest is what brings a library into existence, so it may create one."""
    from projectsummer.core import db as db_module

    fresh = tmp_path / "new.duckdb"
    db_module.close_connection()
    try:
        result = runner.invoke(build_app(), ["--db", str(fresh), "ingest", str(export)])
    finally:
        db_module.close_connection()

    assert result.exit_code == 0
    assert fresh.exists()


def test_the_refusal_says_how_to_create_one(tmp_path):
    from projectsummer.core import db as db_module

    db_module.close_connection()
    try:
        result = runner.invoke(
            build_app(), ["--db", str(tmp_path / "typo.duckdb"), "overview"]
        )
    finally:
        db_module.close_connection()

    assert "ingest" in flat(output_of(result))


def test_an_existing_db_path_is_used_normally(tmp_path, export):
    from projectsummer.core import db as db_module

    existing = tmp_path / "library.duckdb"
    db_module.close_connection()
    try:
        runner.invoke(build_app(), ["--db", str(existing), "ingest", str(export)])
        db_module.close_connection()
        result = runner.invoke(build_app(), ["--db", str(existing), "overview"])
    finally:
        db_module.close_connection()

    assert result.exit_code == 0
    assert "Films imported" in result.output


# --------------------------------------------------- serving commands block

def _fake_plugin(*, serves: bool):
    """A Plugin built by hand, so the branch can be tested without a server."""
    return registry.Plugin(
        name="fake",
        func=lambda: {"url": "http://localhost:4213/"},
        category="explore",
        summary="Fake.",
        description="Fake.",
        param_help={},
        help_text="Fake.",
        serves=serves,
    )


def test_a_serving_command_keeps_the_process_alive(monkeypatch, empty_conn):
    """Otherwise the server it started dies the moment the command returns."""
    from projectsummer import cli

    waited: list[bool] = []
    monkeypatch.setattr(cli, "_serve_until_interrupted", lambda: waited.append(True))

    cli._build_command(_fake_plugin(serves=True))()
    assert waited == [True]


def test_a_normal_command_does_not_block(monkeypatch, empty_conn):
    from projectsummer import cli

    waited: list[bool] = []
    monkeypatch.setattr(cli, "_serve_until_interrupted", lambda: waited.append(True))

    cli._build_command(_fake_plugin(serves=False))()
    assert waited == []


# ----------------------------------------------------------- the command name

def test_the_command_is_called_summer(app):
    """Typer prints this in every usage line and error, so it must not drift."""
    result = runner.invoke(app, ["--help"])
    assert "Usage: summer" in result.output


def test_the_console_script_matches_the_app_name():
    """pyproject defines the installed commands; the CLI names itself. One name."""
    import tomllib
    from pathlib import Path as _Path

    pyproject = _Path(__file__).resolve().parent.parent / "pyproject.toml"
    scripts = tomllib.loads(pyproject.read_text(encoding="utf-8"))["project"]["scripts"]

    assert scripts == {
        "summer": "projectsummer.cli:main",
        "summer-mcp": "projectsummer.mcp_server:main",
    }


def test_error_messages_suggest_the_right_command(tmp_path):
    from projectsummer.core import db as db_module

    db_module.close_connection()
    try:
        result = runner.invoke(
            build_app(), ["--db", str(tmp_path / "typo.duckdb"), "overview"]
        )
    finally:
        db_module.close_connection()

    assert "summer --db" in flat(output_of(result))


# ------------------------------------------------------------ progress output

def _render_progress(*, terminal: bool, count: int = 5) -> str:
    """Drive TerminalProgress against a captured console."""
    import io

    from rich.console import Console

    from projectsummer import cli
    from projectsummer.core import progress as progress_api

    buffer = io.StringIO()
    original = cli.console
    cli.console = Console(file=buffer, force_terminal=terminal, width=90)
    try:
        with progress_api.reporting_to(cli.TerminalProgress()):
            for _ in progress_api.track(range(count), "Doing the thing"):
                pass
            progress_api.note("Nearly there")
    finally:
        cli.console = original
    return buffer.getvalue()


def test_progress_is_drawn_on_a_terminal(monkeypatch):
    # Rich suppresses live redraws under TERM=dumb even with force_terminal.
    monkeypatch.setenv("TERM", "xterm")
    output = _render_progress(terminal=True)
    assert "Doing the thing" in output
    assert "5/5" in output
    assert "Nearly there" in output


def test_progress_is_silent_when_output_is_redirected():
    """A bar redrawing itself into a pipe or log file is noise."""
    assert _render_progress(terminal=False).strip() == ""


def test_json_output_has_no_progress_mixed_into_it(app, empty_conn, export):
    """Progress on stdout would make the JSON unparseable."""
    result = runner.invoke(app, ["ingest", str(export), "--json"])
    assert result.exit_code == 0
    json.loads(result.output)  # would raise if anything else were printed


def test_a_command_still_works_with_a_reporter_installed(app, conn):
    """The CLI installs one for every command, including instant ones."""
    result = runner.invoke(app, ["random-watchlist-pick", "--seed", "3"])
    assert result.exit_code == 0
    assert "Title" in result.output


def test_the_reporter_is_removed_after_a_command_fails(app, empty_conn):
    from projectsummer.core import progress as progress_api

    result = runner.invoke(app, ["random-watchlist-pick"])
    assert result.exit_code == 1
    assert progress_api.current_reporter() is None


def test_version_and_doctor_do_not_create_a_database(app, tmp_path, monkeypatch):
    path = tmp_path / "missing.duckdb"
    monkeypatch.setenv("TMDB_API_KEY", "example-private")
    result = runner.invoke(app, ["--db", str(path), "doctor", "--json"])
    assert result.exit_code == 0
    assert "example-private" not in result.output
    assert any(c["area"] == "library" for c in json.loads(result.stdout)["checks"])
    assert runner.invoke(app, ["--db", str(path), "--version"]).exit_code == 0
    assert not path.exists()


def test_doctor_online_redacts_credentials_on_failure(app, tmp_path, monkeypatch):
    import requests

    def reject(*args, **kwargs):
        raise requests.HTTPError("private-credential")

    monkeypatch.setenv("TMDB_API_KEY", "private-credential")
    monkeypatch.setattr(requests.Session, "get", reject)
    result = runner.invoke(app, ["--db", str(tmp_path / "missing"), "doctor", "--online", "--json"])
    assert result.exit_code == 1
    assert "private-credential" not in result.output
    assert any(c["status"] == "fail" for c in json.loads(result.stdout)["checks"])


def test_doctor_does_not_bootstrap_an_old_schema(app, tmp_path):
    import duckdb

    path = tmp_path / "old.duckdb"
    with duckdb.connect(str(path)) as conn:
        conn.execute("CREATE TABLE legacy (id INTEGER)")
    result = runner.invoke(app, ["--db", str(path), "doctor", "--json"])
    assert result.exit_code == 1
    assert any(c["area"] == "library" and c["status"] == "fail" for c in json.loads(result.stdout)["checks"])
    with duckdb.connect(str(path), read_only=True) as conn:
        assert conn.execute("SHOW TABLES").fetchall() == [("legacy",)]


@pytest.mark.parametrize("title", ["千と千尋の神隠し", "霸王别姬", "살인의 추억"])
def test_wide_titles_fit_when_terminal_has_room(monkeypatch, title):
    import io

    from rich.console import Console

    from projectsummer import cli

    buffer = io.StringIO()
    monkeypatch.setattr(cli, "console", Console(file=buffer, width=100))
    cli._render_rows([{"title": title, "year": 2001}])
    assert title in buffer.getvalue()
