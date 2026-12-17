import ast
import os
import pathlib
import subprocess
import sys
import textwrap
import typing

import pytest

from community_of_python_flake8_plugin.checks.string_comment import StringCommentCheck
from community_of_python_flake8_plugin.checks.temp_var import TempVarCheck


def check_source(
    check_class: type[StringCommentCheck] | type[TempVarCheck], source_text: str
) -> list[tuple[int, int, str]]:
    syntax_tree: typing.Final = ast.parse(textwrap.dedent(source_text))
    check_instance: typing.Final = check_class(syntax_tree=syntax_tree)
    check_instance.visit(syntax_tree)
    return [
        (one_violation.line_number, one_violation.column_number, one_violation.violation_code.code)
        for one_violation in check_instance.violations
    ]


@pytest.mark.parametrize(
    "function_body",
    [
        "temporary = build_value()\nreturn temporary",
        "temporary = build_value()\nreturn consume(\n    temporary,\n)",
        "temporary: object = build_value()\nreturn consume(\n    temporary,\n)",
        "temporary = build_value()\n\n# explanation\nreturn temporary",
        "temporary = build_value(); return temporary",
        "temporary = build_value()\nif temporary:\n    return True",
        "temporary = build_value()\nreturn temporary and other_value",
        "temporary = build_value()\nreturn 1 if temporary else 2",
        "temporary = build_value()\nreturn temporary < limit < maximum",
    ],
)
def test_next_statement_is_reported(function_body: str) -> None:
    source_text: typing.Final = "def consume_value():\n" + textwrap.indent(function_body, "    ")
    assert check_source(TempVarCheck, source_text) == [(2, 4, "COP011")]


@pytest.mark.parametrize(
    "function_body",
    [
        "temporary = build_value()\nreturn consume(temporary, temporary)",
        "temporary = build_value()\nother_call()\nreturn temporary",
        "temporary = build_value()\nif condition:\n    return temporary",
        "temporary = build_value()\nwhile temporary:\n    break",
        "temporary = build_value()\nassert temporary",
        "temporary = build_value()\nreturn lambda: temporary",
        "temporary = build_value()\nreturn [temporary for item in items]",
        "temporary = build_value()\nreturn (temporary for item in items)",
        "temporary = build_value()\nreturn condition and temporary",
        "temporary = build_value()\nreturn temporary if condition else None",
        "temporary = build_value()\nreturn low < limit < temporary",
        "temporary = build_value()\ndef read_value():\n    return temporary",
        "global temporary\ntemporary = build_value()\nreturn temporary",
        "nonlocal temporary\ntemporary = build_value()\nreturn temporary",
        "temporary = other = build_value()\nreturn temporary",
        "temporary, other = build_value()\nreturn temporary",
        "temporary: object\nreturn temporary",
        "temporary = build_value(\n    argument,\n)\nreturn temporary",
        "_temporary = build_value()\nreturn _temporary",
        "temporary = build_value()\ntemporary = replace_value()\nreturn temporary",
        "temporary = build_value()\nreturn temporary\ndef closure():\n    return temporary",
    ],
)
def test_non_temporary_or_deferred_use_is_allowed(function_body: str) -> None:
    source_text: typing.Final = "def consume_value():\n" + textwrap.indent(function_body, "    ")
    assert check_source(TempVarCheck, source_text) == []


def test_nested_function_is_reported_once() -> None:
    assert check_source(
        TempVarCheck,
        """
        def outer_function():
            def inner_function():
                temporary = build_value()
                return consume(
                    temporary,
                )
            return inner_function
    """,
    ) == [(4, 8, "COP011")]


def test_regression_multiline_consumer_one_load() -> None:
    assert check_source(
        TempVarCheck,
        """
        async def make_request():
            request_label = settings.request_label
            response = await http_client.get(
                headers={"X-Label": request_label},
            )
            response.raise_for_status()
            return response
    """,
    ) == [(3, 4, "COP011")]


def test_multiline_consumer_two_reads_is_allowed() -> None:
    assert (
        check_source(
            TempVarCheck,
            """
        async def make_request():
            request_label = settings.request_label
            response = await http_client.get(
                headers={"X-Label": f"Label {request_label}" if request_label else "Label"},
            )
            response.raise_for_status()
            return response
    """,
        )
        == []
    )


@pytest.mark.parametrize(
    "source_text",
    [
        'def run_task():\n    pass\n    "comment"',
        'async def run_task():\n    pass\n    """comment"""',
        'def run_task():\n    if condition:\n        "comment"',
        'def run_task():\n    try:\n        pass\n    finally:\n        "comment"',
        'def run_task():\n    "docstring"\n    "additional string"',
        'def outer_task():\n    def inner_task():\n        pass\n        "comment"',
        'class Example:\n    def run_task(self):\n        pass\n        "comment"',
    ],
)
def test_string_comments_are_reported(source_text: str) -> None:
    check_results: typing.Final = check_source(StringCommentCheck, source_text)
    assert len(check_results) == 1
    assert check_results[0][2] == "COP018"


@pytest.mark.parametrize(
    "source_text",
    [
        'def run_task():\n    "docstring"\n    pass',
        'async def run_task():\n    """docstring"""\n    pass',
        'class Example:\n    field: str\n    "attribute docstring"',
        'class Example(BaseModel):\n    field: str = "default"\n    "attribute docstring"',
        'def run_task():\n    class Example:\n        field: str\n        "attribute docstring"',
        'def outer_task():\n    def inner_task():\n        "docstring"\n        pass',
        '"module docstring"\nfield = 1\n"module attribute docstring"',
        'def run_task():\n    message = "text"\n    return message',
        'def run_task():\n    return "text"',
        'def run_task():\n    consume("text")',
        'def run_task():\n    f"{side_effect()}"',
    ],
)
def test_documentation_and_used_strings_are_allowed(source_text: str) -> None:
    assert check_source(StringCommentCheck, source_text) == []


@pytest.mark.parametrize(
    "function_body",
    [
        "temporary = get_error_class()\ntry:\n    do_work()\nexcept temporary:\n    recover()",
        "temporary = do_check()\nmatch value:\n    case 1 if temporary:\n        act()",
    ],
)
def test_exception_types_and_match_guards_are_deferred(function_body: str) -> None:
    source_text: typing.Final = "def consume_value():\n" + textwrap.indent(function_body, "    ")
    assert check_source(TempVarCheck, source_text) == []


@pytest.mark.parametrize(
    ("source_text", "expected_code"),
    [
        ('def run_task():\n    pass\n    "comment"', "COP018"),
        ('def run_task():\n    "docstring"\n    pass', None),
        ('class Example:\n    field: str\n    "attribute docstring"', None),
        ('def run_task():\n    pass\n    "comment"  # noqa: COP018 -- intentional fixture', None),
        ("def run_task():\n    temporary = build_value()\n    return consume(\n        temporary,\n    )", "COP011"),
    ],
)
def test_flake8_cli_exit_status_and_noqa(source_text: str, expected_code: str | None) -> None:
    environment: typing.Final = dict(os.environ, PYTHONPATH=str(pathlib.Path(__file__).resolve().parents[1] / "src"))  # noqa: COP011 -- name documents subprocess boundary
    cli_result: typing.Final = subprocess.run(  # noqa: S603 -- fixed interpreter and module invocation
        [sys.executable, "-m", "flake8", "--isolated", "--select=COP011,COP018", "-"],
        input=source_text,
        text=True,
        capture_output=True,
        env=environment,
        check=False,
    )
    assert cli_result.returncode == (1 if expected_code else 0), cli_result.stderr
    if expected_code:
        assert expected_code in cli_result.stdout
