from household.sops import find_sop, group_by_domain, load_sops, search


def write(vault, name, text):
    d = vault / "SOPs"
    d.mkdir(exist_ok=True)
    (d / name).write_text(text, encoding="utf-8")


def isolate(vault):
    for p in (vault / "SOPs").iterdir():
        p.unlink()


def test_load_reads_frontmatter_and_falls_back_for_title(vault):
    isolate(vault)
    write(vault, "a.md", "---\ntitle: Alpha\ndomain: home\nupdated: 2026-11-26\nstatus: active\n---\nBody\n")
    write(vault, "b.md", "# Bee\nbuzz\n")
    write(vault, "c.md", "just text\n")
    a, b, c = load_sops(vault)
    assert (a.name, a.title, a.domain, a.updated, a.status) == ("a.md", "Alpha", "home", "2026-11-26", "active")
    assert a.body == "Body\n"
    assert (b.title, b.domain, b.updated, b.status) == ("Bee", "Other", None, None)
    assert c.title == "c"


def test_load_skips_underscore_dot_and_non_md(vault):
    isolate(vault)
    write(vault, "ok.md", "# Ok\n")
    write(vault, "_x.md", "# X\n")
    write(vault, ".y.md", "# Y\n")
    write(vault, "z.txt", "Z\n")
    assert [s.name for s in load_sops(vault)] == ["ok.md"]


def test_load_survives_broken_yaml(vault):
    isolate(vault)
    write(vault, "br.md", "---\ntitle: [unclosed\n---\n# Broke\n")
    (s,) = load_sops(vault)
    assert (s.title, s.domain) == ("Broke", "Other")


def test_load_survives_invalid_utf8(vault):
    isolate(vault)
    (vault / "SOPs" / "bad.md").write_bytes(b"# Ok\n\xff\xfe")
    (s,) = load_sops(vault)
    assert s.title == "Ok"


def test_load_missing_sops_dir_is_empty(tmp_path):
    assert load_sops(tmp_path) == []


def test_group_alphabetical_other_last_retired_hidden(vault):
    isolate(vault)
    write(vault, "h1.md", "---\ntitle: H1\ndomain: home\n---\n")
    write(vault, "h2.md", "---\ntitle: H2\ndomain: home\nstatus: retired\n---\n")
    write(vault, "f.md", "---\ntitle: F\ndomain: finances\n---\n")
    write(vault, "o.md", "# Loose\n")
    sops = load_sops(vault)
    names = lambda g: [(d, [s.name for s in ss]) for d, ss in g]
    assert names(group_by_domain(sops)) == [
        ("finances", ["f.md"]), ("home", ["h1.md"]), ("Other", ["o.md"])]
    assert names(group_by_domain(sops, include_retired=True))[1] == ("home", ["h1.md", "h2.md"])


def test_search_and_of_words_case_insensitive(vault):
    isolate(vault)
    write(vault, "d.md", "# Dryer\nClean the lint trap.\n")
    write(vault, "e.md", "# Oven\nNo dryer here.\n")
    hits = search(load_sops(vault), "Dryer LINT")
    assert [h.sop.name for h in hits] == ["d.md"]


def test_search_ranks_title_matches_first(vault):
    isolate(vault)
    write(vault, "a.md", "# Garage\ndryer dryer dryer mention\n")
    write(vault, "z.md", "# Dryer\nonce\n")
    assert [h.sop.name for h in search(load_sops(vault), "dryer")] == ["z.md", "a.md"]


def test_search_returns_matching_lines_max_three(vault):
    isolate(vault)
    write(vault, "a.md", "# A\nfoo 1\nbar\nfoo 2\nfoo 3\nfoo 4\n")
    (hit,) = search(load_sops(vault), "foo")
    assert hit.lines == ["foo 1", "foo 2", "foo 3"]


def test_search_hides_retired_unless_asked(vault):
    isolate(vault)
    write(vault, "r.md", "---\nstatus: retired\n---\n# Old\nwidget\n")
    sops = load_sops(vault)
    assert search(sops, "widget") == []
    assert len(search(sops, "widget", include_retired=True)) == 1


def test_find_sop_exact_name_only(vault):
    isolate(vault)
    write(vault, "a.md", "# A\n")
    sops = load_sops(vault)
    assert find_sop(sops, "a.md").name == "a.md"
    assert find_sop(sops, "../household") is None
    assert find_sop(sops, "a") is None


def test_load_survives_impossible_date(vault):
    isolate(vault)
    write(vault, "d.md", "---\nupdated: 2026-13-45\n---\n# Dated\n")
    write(vault, "e.md", "# Fine\n")
    sops = load_sops(vault)
    assert [(s.title, s.domain) for s in sops] == [("Dated", "Other"), ("Fine", "Other")]


def test_load_skips_broken_symlink(vault):
    isolate(vault)
    write(vault, "ok.md", "# Ok\n")
    (vault / "SOPs" / "dangling.md").symlink_to(vault / "nowhere.md")
    assert [s.name for s in load_sops(vault)] == ["ok.md"]


def test_load_skips_fifo_without_hanging(vault):
    import os
    import threading
    isolate(vault)
    write(vault, "ok.md", "# Ok\n")
    os.mkfifo(vault / "SOPs" / "pipe.md")
    result = []
    t = threading.Thread(target=lambda: result.append(load_sops(vault)), daemon=True)
    t.start()
    t.join(timeout=5)
    assert not t.is_alive(), "load_sops hung on a FIFO"
    assert [s.name for s in result[0]] == ["ok.md"]


def test_load_skips_unreadable_file(vault):
    import os
    import pytest
    isolate(vault)
    write(vault, "ok.md", "# Ok\n")
    write(vault, "locked.md", "# Locked\n")
    locked = vault / "SOPs" / "locked.md"
    locked.chmod(0)
    try:
        if os.access(locked, os.R_OK):
            pytest.skip("running as root; chmod 000 is still readable")
        assert [s.name for s in load_sops(vault)] == ["ok.md"]
    finally:
        locked.chmod(0o644)


def test_status_is_normalised_so_retired_is_case_and_space_insensitive(vault):
    isolate(vault)
    for i, s in enumerate(["Retired", "RETIRED", " retired ", "active"]):
        write(vault, f"s{i}.md", f"---\ntitle: S{i}\nstatus: {s}\n---\nBody\n")
    sops = load_sops(vault)
    assert [s.status for s in sops] == ["retired", "retired", "retired", "active"]
    assert [s.name for s in group_by_domain(sops)[0][1]] == ["s3.md"]
    assert search(sops, "body") and [h.sop.name for h in search(sops, "body")] == ["s3.md"]


def test_non_utf8_file_names_are_skipped(vault):
    import os
    isolate(vault)
    write(vault, "ok.md", "# Ok\n")
    try:
        fd = os.open(os.fsencode(vault / "SOPs") + b"/caf\xe9.md", os.O_CREAT | os.O_WRONLY)
        os.close(fd)
    except OSError:
        import pytest
        pytest.skip("filesystem refuses non-UTF-8 names")
    assert [s.name for s in load_sops(vault)] == ["ok.md"]
