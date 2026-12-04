from features.floor_setup import state


def test_role_defaults_to_standby(tmp_path):
    assert state.read_role(tmp_path) == "standby"


def test_role_roundtrip(tmp_path):
    state.write_role(tmp_path, "host")
    assert state.read_role(tmp_path) == "host"
    assert "changed" in (tmp_path / ".config/lmf/floor-state.toml").read_text()
    state.write_role(tmp_path, "standby")
    assert state.read_role(tmp_path) == "standby"
