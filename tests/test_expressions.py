import pytest

from redtogreen.github.expressions import evaluate, fill_in, is_true

CONTEXT = {
    "matrix": {"python-version": "3.11", "os": "ubuntu-latest", "config": {"extra": "all"}},
    "runner": {"os": "Linux"},
    "env": {"COVERAGE": "true"},
}


@pytest.mark.parametrize(
    ("expression", "value"),
    [
        ("matrix.python-version", "3.11"),
        ("matrix['python-version']", "3.11"),
        ("matrix.config.extra", "all"),
        ("runner.os == 'linux'", True),
        ("matrix.python-version != '3.11'", False),
        ("matrix.os == 'windows-latest' && 'a' || 'b'", "b"),
        ("!(runner.os == 'Windows') && 'yes'", "yes"),
        ("startsWith(matrix.os, 'ubuntu')", True),
        ('contains(fromJSON(\'["3.10", "3.11"]\'), matrix.python-version)', True),
        ("format('{0}-{1}', runner.os, 'x')", "Linux-x"),
        ('fromJSON(\'{"ubuntu-latest": "ubuntu-24.04"}\')[matrix.os]', "ubuntu-24.04"),
        ("'it''s'", "it's"),
        ("1 < 2", True),
        ("null == ''", True),
        ("secrets.TOKEN", None),
        ("hashFiles('**/lock')", None),
        ("fromJSON(needs.setup.outputs.versions)[0]", None),
        ("startsWith(matrix.os)", None),
        ("matrix.os ==", None),
        ("%%", None),
    ],
)
def test_expressions_are_evaluated_as_on_github(expression: str, value: object) -> None:
    assert evaluate(expression, CONTEXT) == value


def test_text_is_filled_in() -> None:
    text = (
        "tox -e py${{ matrix.python-version }} ${{ secrets.TOKEN }}| ${{ env.COVERAGE == 'true' }}"
    )

    assert fill_in(text, CONTEXT) == "tox -e py3.11 | true"


@pytest.mark.parametrize(
    ("condition", "expected"),
    [
        (True, True),
        ("always()", True),
        ("failure()", False),
        ("${{ runner.os == 'Windows' }}", False),
        ("steps.cache.outputs.cache-hit != 'true'", True),
    ],
)
def test_conditions_work_with_and_without_brackets(condition: str | bool, expected: bool) -> None:
    assert is_true(condition, CONTEXT) is expected
