"""The dependency audit must preserve the caller's environment and interpreter."""

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest


def prepare(tmp_path, *, missing_tool=False):
    root = tmp_path / "project"
    scripts = root / "scripts"
    scripts.mkdir(parents=True)
    shutil.copyfile(
        Path(__file__).parents[1] / "scripts/audit_dependencies.py",
        scripts / "audit_dependencies.py",
    )
    (root / "uv.lock").write_text("# synthetic locked dependency fixture\n")
    tools = tmp_path / "tools"
    tools.mkdir()
    uv = tools / "uv"
    uv.write_text(
        "#!" + sys.executable + "\n"
        "import json, pathlib, sys\n"
        "if sys.argv[1] == 'export':\n"
        " print('fixture-dependency==1.0 --hash=sha256:' + 'a' * 64)\n"
        "else:\n"
        " pathlib.Path('.venv').mkdir(exist_ok=True)\n"
        " pathlib.Path('.venv/unexpected-sync').write_text('allocated')\n"
        " path = pathlib.Path(sys.argv[sys.argv.index('--output') + 1])\n"
        " path.write_text(json.dumps({'dependencies': "
        "[{'name':'fixture-dependency','version':'1.0','vulns':[]}]}))\n"
    )
    uv.chmod(0o700)
    modules = tmp_path / "modules"
    package = modules / "pip_audit"
    package.mkdir(parents=True)
    (package / "__init__.py").write_text(
        "raise ModuleNotFoundError('selected audit tool unavailable')\n" if missing_tool else ""
    )
    (package / "__main__.py").write_text(
        "import json, pathlib, sys\n"
        "required = {'--require-hashes', '--disable-pip', '--strict'}\n"
        "assert required <= set(sys.argv)\n"
        "pathlib.Path('audit-interpreter.json').write_text(json.dumps(sys.executable))\n"
        "path = pathlib.Path(sys.argv[sys.argv.index('--output') + 1])\n"
        "path.write_text(json.dumps({'dependencies': "
        "[{'name':'fixture-dependency','version':'1.0','vulns':[]}]}))\n"
    )
    environment = {
        **os.environ,
        "PATH": str(tools) + os.pathsep + os.environ["PATH"],
        "PYTHONPATH": str(modules),
        "PYTHONDONTWRITEBYTECODE": "1",
        "TMPDIR": str(tmp_path),
    }
    return root, environment


@pytest.mark.parametrize("existing_environment", [False, True])
def test_fresh_audit_preserves_environment_and_selected_interpreter(tmp_path, existing_environment):
    root, environment = prepare(tmp_path)
    if existing_environment:
        (root / ".venv").mkdir()
        (root / ".venv/original-state").write_bytes(b"keep this environment unchanged")
    original = {
        str(p.relative_to(root / ".venv")): p.read_bytes()
        for p in (root / ".venv").rglob("*")
        if p.is_file()
    }
    result = subprocess.run(
        [
            sys.executable,
            "-B",
            str(root / "scripts/audit_dependencies.py"),
            "--output",
            str(root / "receipt.json"),
        ],
        cwd=root,
        env=environment,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert (root / ".venv").exists() is existing_environment
    assert {
        str(p.relative_to(root / ".venv")): p.read_bytes()
        for p in (root / ".venv").rglob("*")
        if p.is_file()
    } == original
    assert json.loads((root / "audit-interpreter.json").read_text()) == sys.executable
    receipt = json.loads((root / "receipt.json").read_text())
    assert receipt["active_locked_dependencies"] == {"fixture-dependency": "1.0"}
    assert receipt["audit_exit_code"] == 0


def test_unavailable_selected_auditor_cannot_sync_an_environment_or_pass(tmp_path):
    root, environment = prepare(tmp_path, missing_tool=True)
    result = subprocess.run(
        [sys.executable, "-B", str(root / "scripts/audit_dependencies.py")],
        cwd=root,
        env=environment,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode != 0
    assert "selected audit tool unavailable" in result.stderr
    assert "Dependency audit failed" in result.stderr
    assert not (root / ".venv").exists()
