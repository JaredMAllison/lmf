"""Venv step tests: the venv is real; pip goes through a recording runner."""
import subprocess

import pytest

from features.floor_setup.config import Config, Repo, Service
from features.floor_setup.core import Ctx, RecordingRunner
from features.floor_setup import venvs


def svc(name, repo, venv=True):
    return Service(name, "writer", "unit", repo, ".", "x", None, venv, {}, None, [], None, None)


@pytest.fixture
def world(tmp_path):
    clone = tmp_path / "clone"
    clone.mkdir()
    (clone / "requirements.txt").write_text("requests\n")
    repo = Repo("app", "u", clone, "main", "ff-only", None)
    cfg = Config(instance=None, repos=[repo], operators=[],
                 services=[svc("a", "app"), svc("b", "app"), svc("c", None), svc("d", "app", False)],
                 secrets={}, backup=None, commit=None)
    ctx = Ctx(cfg, tmp_path, RecordingRunner(), dry=False)
    return {"ctx": ctx, "clone": clone}


def step(w):
    return venvs.venv_steps(w["ctx"].cfg)[0]


def test_one_step_per_venv_repo(world):
    assert len(venvs.venv_steps(world["ctx"].cfg)) == 1


def test_creates_venv_and_installs_requirements(world):
    ctx = world["ctx"]
    assert step(world).apply(ctx).state == "installed"
    py = venvs.venv_python(ctx, "app")
    assert py.exists()
    assert ctx.runner.calls == [[str(py), "-m", "pip", "install", "-r",
                                 str(world["clone"] / "requirements.txt")]]


def test_unchanged_when_requirements_hash_matches(world):
    ctx = world["ctx"]
    step(world).apply(ctx)
    ctx.runner.calls.clear()
    assert step(world).apply(ctx).state == "unchanged"
    assert ctx.runner.calls == []


def test_requirements_change_triggers_reinstall(world):
    ctx = world["ctx"]
    step(world).apply(ctx)
    ctx.runner.calls.clear()
    (world["clone"] / "requirements.txt").write_text("requests\nflask\n")
    assert step(world).apply(ctx).state == "installed"
    assert len(ctx.runner.mutating_calls()) == 1


def test_plan_changes_nothing(world):
    ctx = world["ctx"]
    assert step(world).plan(ctx).state == "would change: create venv + install requirements"
    assert not venvs.venv_dir(ctx, "app").exists() and ctx.runner.calls == []


def test_pip_failure_reports_and_retries(world):
    ctx = world["ctx"]
    py = str(venvs.venv_python(ctx, "app"))
    step(world).apply(ctx)  # real venv + stamp
    (venvs.venv_dir(ctx, "app") / venvs.STAMP).unlink()
    ctx.runner.responses[(py, "-m", "pip")] = subprocess.CompletedProcess([], 1, "", "boom\nno matching dist")
    r = step(world).apply(ctx)
    assert r.state == "failed (pip install: no matching dist)"
    assert not (venvs.venv_dir(ctx, "app") / venvs.STAMP).exists()
    ctx.runner.responses.clear()
    assert step(world).apply(ctx).state == "installed"


def test_no_requirements_creates_venv_without_pip(world):
    ctx = world["ctx"]
    (world["clone"] / "requirements.txt").unlink()
    assert step(world).apply(ctx).state == "installed"
    assert ctx.runner.calls == []
    assert step(world).apply(ctx).state == "unchanged"


def test_half_created_venv_is_recreated(world):
    ctx = world["ctx"]
    py = venvs.venv_python(ctx, "app")
    py.parent.mkdir(parents=True)
    py.write_text("")  # interpreter exists, but no completion marker
    assert step(world).plan(ctx).state == "would change: create venv + install requirements"
    assert step(world).apply(ctx).state == "installed"
    assert (venvs.venv_dir(ctx, "app") / venvs.OK_MARKER).is_file()
    assert (venvs.venv_dir(ctx, "app") / "pyvenv.cfg").is_file()
    ctx.runner.calls.clear()
    assert step(world).apply(ctx).state == "unchanged"
