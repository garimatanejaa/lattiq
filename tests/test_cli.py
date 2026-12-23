import stat

from lattiq.cli import init


def test_init_makes_private_env_and_never_overwrites(tmp_path):
    assert len(init(tmp_path)) == 2
    env = tmp_path / ".env"
    assert stat.S_IMODE(env.stat().st_mode) == 0o600
    before = env.read_text()
    assert init(tmp_path) == [] and env.read_text() == before


def test_old_python_gets_a_clear_message():
    import subprocess
    import sys
    from pathlib import Path

    src = Path(__file__).resolve().parent.parent / "src"
    code = f"import sys; sys.version_info = (3, 9, 6); sys.path.insert(0, {str(src)!r}); import lattiq.cli"
    run = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
    assert run.returncode == 1 and "needs Python 3.11 or newer" in run.stderr and "Traceback" not in run.stderr
