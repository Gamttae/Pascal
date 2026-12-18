"""TDD for engine.git_path unquoting."""

from engine.git_path import unquote_git_path


def test_unquote_git_path_decodes_valid_octal_utf8():
    assert unquote_git_path('"b/\\303\\251.txt"') == "b/é.txt"
    assert unquote_git_path('"b/\\377.txt"') == "b/\ufffd.txt"


def test_unquote_git_path_out_of_range_octal_stays_total():
    """Regression #1936: octal escapes above \\377 are not bytes and
    must degrade to literal text instead of raising ValueError from
    bytearray.append."""
    assert unquote_git_path('"b/\\400.txt"') == "b/\\400.txt"
    assert unquote_git_path('"b/\\777.txt"') == "b/\\777.txt"
    assert unquote_git_path('"b/\\303\\251\\400.txt"') == "b/é\\400.txt"


def test_unquote_git_path_replaces_lone_surrogates():
    """Regression #1517: lone surrogates in C-quoted git paths must not
    crash with UnicodeEncodeError."""
    from scripts.review import parse_unified_diff

    assert unquote_git_path('"b/\ud800.txt"') == "b/\ufffd.txt"
    assert unquote_git_path('"b/\\\ud800.txt"') == "b/\ufffd.txt"
    parsed = parse_unified_diff(
        'diff --git "a/\ud800.txt" "b/\ud800.txt"\n@@ -1 +1 @@\n+x\n'
    )
    assert parsed == [{"filename": "\ufffd.txt", "patch": "@@ -1 +1 @@\n+x\n"}]
