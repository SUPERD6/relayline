"""#1005: `_unquote` reads a C-quoted name written with core.quotepath=false: the non-ASCII characters stay as they
are inside the quotes, only the double quote, backslash and control characters are escaped. Pure string tests: no
file system, no git."""
import pytest

from ccx.workspace import _cquote, _readable, _unquote

ZH = "中文"          # two Chinese characters
BS = "\\"


@pytest.mark.parametrize("quoted, real", [
    ('"' + ZH + '\\"x.txt"', ZH + '"x.txt'),                  # raw Chinese + escaped double quote
    ('"' + ZH + '\\\\x.txt"', ZH + BS + "x.txt"),             # raw Chinese + escaped backslash
    ('"' + ZH + '\\t.txt"', ZH + "\t.txt"),                   # raw Chinese + \t
    ('"a\\n' + ZH + '"', "a\n" + ZH),                         # control letter before the Chinese
    ('"' + ZH + '\\303\\244.txt"', ZH + "ä.txt"),        # raw Chinese + an octal-escaped character
    ('"ä\\"b"', 'ä"b'),                             # Latin-1 range character
    ('"\U0001f600\\"b"', '\U0001f600"b'),                     # outside the BMP
])
def test_raw_non_ascii_inside_quotes_is_read_back(quoted, real):
    assert _unquote(quoted) == real


@pytest.mark.parametrize("quoted, real", [
    ('"\\347\\254\\224\\350\\256\\260.txt"', "笔记.txt"),
    ('"a\\"b.txt"', 'a"b.txt'),
    ('"a\\\\b"', "a" + BS + "b"),
    ('"a\\tb\\n"', "a\tb\n"),
    ('"\\a\\b\\v\\f\\r"', "\a\b\v\f\r"),
    ('"\\001\\037\\177"', "\x01\x1f\x7f"),
    ("plain.txt", "plain.txt"),
    ('"u\\\\u4e2d"', "u" + BS + "u4e2d"),                     # a real backslash followed by "u4e2d" stays literal
])
def test_existing_forms_are_unchanged(quoted, real):
    assert _unquote(quoted) == real


@pytest.mark.parametrize("name", [
    "plain.txt", ZH + ".txt", 'a"b', "a" + BS + "b", "a\tb", "a\nb", "\x01\x7f", ZH + '"' + BS + "\t" + ZH,
    '"' + ZH + '"', "\U0001f600" + '"', "café\r",
])
def test_round_trip(name):
    assert _unquote(_cquote(name.encode("utf-8"))) == name


def test_broken_input_still_raises_value_error_and_is_not_readable():
    for bad in ('"\\377"', '"' + ZH + '\\377"', '"\\"', '"\\x4"'):
        with pytest.raises(ValueError):
            _unquote(bad)
        assert not _readable(bad)


def test_lone_surrogate_stays_an_escape_literal_as_before():
    # a lone surrogate (from surrogateescape) has no UTF-8 form: it stays the text \udce4, like before the fix
    name = '"a\udce4\\"b"'
    assert _unquote(name) == "a" + BS + 'udce4"b'
    assert _readable(name) is True
