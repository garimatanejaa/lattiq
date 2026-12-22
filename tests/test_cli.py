import stat

from starchart.cli import init


def test_init_makes_private_env_and_never_overwrites(tmp_path):
    assert len(init(tmp_path)) == 2
    env = tmp_path / ".env"
    assert stat.S_IMODE(env.stat().st_mode) == 0o600
    before = env.read_text()
    assert init(tmp_path) == [] and env.read_text() == before
