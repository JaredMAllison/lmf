from features.vault_schema.linkindex import LinkIndex
from features.vault_schema.frontmatter import extract_links

IDX = LinkIndex([
    ("Projects/Alpha.md", "project"),
    ("Projects/dup.md", "project"),
    ("Thinking/dup.md", "thinking"),
    ("Root.md", "note"),
    ("Images/pic.png", None),
])


def test_stem_lookup_is_case_insensitive():
    assert IDX.lookup("alpha") == [("Projects/Alpha.md", "project")]


def test_path_lookup_disambiguates():
    assert IDX.lookup("Thinking/dup") == [("Thinking/dup.md", "thinking")]


def test_ambiguous_stem_returns_all():
    assert sorted(IDX.lookup("dup")) == [("Projects/dup.md", "project"), ("Thinking/dup.md", "thinking")]


def test_md_suffix_is_accepted():
    assert IDX.lookup("Root.md") == [("Root.md", "note")]


def test_non_markdown_file_resolves_by_full_name():
    assert IDX.lookup("pic.png") == [("Images/pic.png", None)]


def test_dangling():
    assert IDX.lookup("nowhere") == []


def test_link_syntax_variants_resolve():
    # Review focus 4: alias, heading, embed, folder path, case
    text = "[[Alpha|A]] [[alpha#Part]] ![[pic.png]] [[Projects/Alpha]] [[ALPHA]]"
    resolved = [IDX.lookup(t) for t in extract_links(text)]
    assert resolved == [
        [("Projects/Alpha.md", "project")],
        [("Projects/Alpha.md", "project")],
        [("Images/pic.png", None)],
        [("Projects/Alpha.md", "project")],
        [("Projects/Alpha.md", "project")],
    ]


def test_folder_path_must_match_folder():
    # Final review Important 5: Obsidian leaves a wrong-folder link unresolved.
    idx = LinkIndex([("Folder/Note.md", "t"), ("X/Sub/Y.md", "t"), ("Z/Other/Y.md", "t")])
    assert idx.lookup("Wrong/Note") == []
    assert idx.lookup("Sub/Y") == [("X/Sub/Y.md", "t")]
    assert idx.lookup("Sub/Y.md") == [("X/Sub/Y.md", "t")]
