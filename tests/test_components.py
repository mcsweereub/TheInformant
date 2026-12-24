"""Installing the other programs, with every command faked: nothing is downloaded or installed."""

import json
import subprocess

import pytest
from typer.testing import CliRunner

from informant import components
from informant.cli import app


class FakePC:
    """Answers the commands components.py runs, and 'installs' what it's told to."""

    def __init__(self, tmp_path, monkeypatch, *, works=True, signed_in=True):
        self.folder = tmp_path / "chromium_headless_shell-1"
        self.works, self.signed_in = works, signed_in
        self.tesseract = self.claude = None
        self.commands = []
        monkeypatch.setattr(components, "tesseract_path", lambda: self.tesseract)
        monkeypatch.setattr(components.claude_code, "find_cli", lambda: self.claude)
        monkeypatch.setattr(components, "_tesseract_command", lambda: ["winget", "install", "tesseract"])
        monkeypatch.setattr(components, "project_home", lambda: None)
        monkeypatch.chdir(tmp_path)
        monkeypatch.setenv("COMPANIES_HOUSE_API_KEY", "x")

    def __call__(self, args, **kwargs):
        text, code = "", 0
        if "--dry-run" in args:
            text = f"Chrome Headless Shell\n  Install location:    {self.folder}\n  Download url: https://x\n"
        elif "auth" in args:
            text = json.dumps({"loggedIn": self.signed_in})
            assert "ANTHROPIC_API_KEY" not in kwargs["env"]
        else:
            self.commands.append(args)
            if not self.works:
                return subprocess.CompletedProcess(args, 1, "", "No connection")
            if "playwright" in args:
                self.folder.mkdir()
                (self.folder / "INSTALLATION_COMPLETE").touch()
            elif args[0] == "winget":
                self.tesseract, code = "tesseract.exe", 1  # the result counts, not the exit code
            else:
                self.claude = "claude"
        return subprocess.CompletedProcess(args, code, text, "")


def states(found):
    return {c.id: c.state for c in found}


def test_installs_only_whats_missing(tmp_path, monkeypatch):
    pc = FakePC(tmp_path, monkeypatch)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-x")
    assert list(states(components.check(pc)).values()) == ["missing"] * 3 + ["ok"]
    assert pc.commands == []  # checking changes nothing
    found, errors = components.install_missing(pc)
    assert set(states(found).values()) == {"ok"} and errors == {} and len(pc.commands) == 3
    components.install_missing(pc)
    assert len(pc.commands) == 3


def test_a_half_finished_browser_download_counts_as_missing(tmp_path, monkeypatch):
    pc = FakePC(tmp_path, monkeypatch)
    pc.folder.mkdir()
    assert not components.browser_installed(pc)


def test_failures_are_explained_and_dont_stop_the_rest(tmp_path, monkeypatch):
    pc = FakePC(tmp_path, monkeypatch, works=False)
    found, errors = components.install_missing(pc)
    assert set(errors) == set(components.INSTALLABLE) and errors["browser"] == "No connection"
    assert len(pc.commands) == 3 and states(found)["browser"] == "missing"


def test_what_only_the_user_can_do(tmp_path, monkeypatch):
    pc = FakePC(tmp_path, monkeypatch, signed_in=False)
    pc.claude = "claude"
    monkeypatch.delenv("COMPANIES_HOUSE_API_KEY")
    found = {c.id: c for c in components.check(pc)}
    assert found["claude_code"].state == "needs_you" and "sign in" in found["claude_code"].detail
    assert found["companies_house_key"].state == "needs_you"
    (tmp_path / ".env").write_text("COMPANIES_HOUSE_API_KEY=secret\n")
    found = {c.id: c for c in components.check(pc)}
    assert found["companies_house_key"].state == "ok" and found["companies_house_key"].detail is None


def test_an_existing_env_file_is_never_touched(tmp_path, monkeypatch):
    monkeypatch.setattr(components, "project_home", lambda: tmp_path)
    (tmp_path / ".env.example").write_text("COMPANIES_HOUSE_API_KEY=\n")
    assert components.create_env_file() == tmp_path / ".env"
    (tmp_path / ".env").write_text("COMPANIES_HOUSE_API_KEY=mine\n")
    assert components.create_env_file() is None
    assert (tmp_path / ".env").read_text() == "COMPANIES_HOUSE_API_KEY=mine\n"


def test_programs_that_cant_start_or_hang_are_reported(tmp_path, monkeypatch):
    def gone(args, **kwargs):
        raise FileNotFoundError

    def hang(args, **kwargs):
        raise subprocess.TimeoutExpired(args, 1)

    FakePC(tmp_path, monkeypatch)
    assert "couldn't start" in components.install("claude_code", gone)
    assert "gave up" in components.install("browser", hang)
    with pytest.raises(ValueError):
        components.install("anything-else")


@pytest.mark.parametrize("state,code", [("ok", 0), ("needs_you", 0), ("missing", 3)])
def test_setup_command(monkeypatch, state, code):
    c = components.Component("browser", "Web browser", "reads [sites]", state, "do [this]")
    monkeypatch.setattr(components, "check", lambda: [c])
    monkeypatch.setattr(components, "install_missing", lambda on_start: ([c], {}))
    for args in (["setup"], ["setup", "--check"]):
        r = CliRunner().invoke(app, args)
        assert r.exit_code == code and "do [this]" in r.output
    r = CliRunner().invoke(app, ["setup", "--json"])
    assert r.exit_code == code and json.loads(r.stdout)["components"][0]["state"] == state
