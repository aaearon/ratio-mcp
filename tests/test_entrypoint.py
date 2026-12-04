import tomllib
from pathlib import Path

from ratio_mcp import __main__ as entry


def test_console_script_target_is_main():
    data = tomllib.loads((Path(__file__).parents[1] / "pyproject.toml").read_text())
    module, _, func = data["project"]["scripts"]["ratio-mcp"].partition(":")
    assert module == entry.__name__
    assert getattr(entry, func) is entry.main



def test_main_without_argv_uses_sys_argv(monkeypatch, capsys):
    monkeypatch.setattr("sys.argv", ["ratio-mcp", "--help"])
    assert entry.main() == 0
    assert "usage:" in capsys.readouterr().out
