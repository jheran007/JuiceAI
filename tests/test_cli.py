from typer.testing import CliRunner

from juice import __version__
from juice.cli import app
from juice.providers import make_provider


def test_version():
    result = CliRunner().invoke(app, ["version"])
    assert result.exit_code == 0
    assert __version__ in result.output


def test_bad_provider_spec():
    import pytest

    with pytest.raises(ValueError):
        make_provider("gpt:4")
    with pytest.raises(ValueError):
        make_provider("local")
