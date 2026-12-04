from features.floor_setup import state


def test_role_defaults_to_standby(tmp_path):
    assert state.read_role(tmp_path) == "standby"


def test_role_roundtrip(tmp_path):
    state.write_role(tmp_path, "host")
    assert state.read_role(tmp_path) == "host"
    assert "changed" in (tmp_path / ".config/lmf/floor-state.toml").read_text()
    state.write_role(tmp_path, "standby")
    assert state.read_role(tmp_path) == "standby"


def test_corrupt_state_is_standby_and_flagged(tmp_path):
    """M1: stop-writers must always work, so a bad file is never a traceback."""
    p = tmp_path / ".config/lmf/floor-state.toml"
    p.parent.mkdir(parents=True)
    for junk in (b"role = [", b"\xff\xfe\x00"):
        p.write_bytes(junk)
        assert state.read_role(tmp_path) == "standby"
        assert state.role_unreadable(tmp_path)
    state.write_role(tmp_path, "host")      # a write repairs it
    assert state.read_role(tmp_path) == "host" and not state.role_unreadable(tmp_path)


def test_write_role_is_atomic_and_leaves_no_temp(tmp_path):
    state.write_role(tmp_path, "host")
    state.write_role(tmp_path, "standby")
    names = sorted(x.name for x in (tmp_path / ".config/lmf").iterdir())
    assert names == ["floor-state.toml"]
