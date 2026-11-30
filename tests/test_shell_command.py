"""
A command line as typed in the platform's shell (utils/shell_command.py):
single quotes for a POSIX shell, double quotes on Windows, where cmd.exe
does not read single quotes as quoting.
"""

import sys

import pytest

from yellowdog_cli.utils.shell_command import shell_command

WINDOW = ["yd", "usage", "--from", "2026-10-01 00:00 UTC", "--by", "namespace"]


def test_a_posix_shell_gets_single_quotes():
    assert shell_command(WINDOW, windows=False) == (
        "yd usage --from '2026-10-01 00:00 UTC' --by namespace"
    )


def test_windows_gets_double_quotes():
    assert shell_command(WINDOW, windows=True) == (
        'yd usage --from "2026-10-01 00:00 UTC" --by namespace'
    )


@pytest.mark.parametrize(
    "word",
    ["a&b", "a|b", "a<b", "a>b", "a^b", "(a)", "100%", "a!b", ""],
)
def test_windows_quotes_what_cmd_would_read_itself(word):
    assert shell_command([word], windows=True) == f'"{word}"'


def test_windows_leaves_a_plain_word_alone():
    assert shell_command(["--where", "cr==render-*"], windows=True) == (
        "--where cr==render-*"
    )


def _windows_words(line: str) -> list[str]:
    """
    A command line split as a Windows program splits it (the Microsoft C
    runtime's rules, as CommandLineToArgvW applies them): 2n backslashes
    before a quote are n and the quote toggles quoting, 2n+1 are n and a
    literal quote, and backslashes before anything else are themselves.
    """
    words: list[str] = []
    word: list[str] = []
    quoted = started = False
    i = 0
    while i < len(line):
        char = line[i]
        if char == "\\":
            run = 0
            while i < len(line) and line[i] == "\\":
                run += 1
                i += 1
            if i < len(line) and line[i] == '"':
                word.append("\\" * (run // 2))
                if run % 2:
                    word.append('"')
                    i += 1
                started = True
            else:
                word.append("\\" * run)
                started = True
            continue
        if char == '"':
            quoted = not quoted
            started = True
        elif char in " \t" and not quoted:
            if started:
                words.append("".join(word))
                word, started = [], False
        else:
            word.append(char)
            started = True
        i += 1
    if started:
        words.append("".join(word))
    return words


@pytest.mark.parametrize(
    "word",
    ['say "hi"', "a\\b c", "trailing\\ ", 'back\\"slash', "end\\", "a&b c"],
)
def test_windows_quoting_is_read_back_as_the_word(word):
    line = shell_command(["yd", word], windows=True)
    assert _windows_words(line) == ["yd", word]
    if sys.platform == "win32":
        import ctypes

        argc = ctypes.c_int()
        split = ctypes.windll.shell32.CommandLineToArgvW  # type: ignore[attr-defined]
        split.restype = ctypes.POINTER(ctypes.c_wchar_p)
        argv = split(line, ctypes.byref(argc))
        assert [argv[n] for n in range(argc.value)] == ["yd", word]


def test_the_platform_decides_by_default(monkeypatch):
    monkeypatch.setattr(sys, "platform", "win32")
    assert '"2026-10-01 00:00 UTC"' in shell_command(WINDOW)
    monkeypatch.setattr(sys, "platform", "darwin")
    assert "'2026-10-01 00:00 UTC'" in shell_command(WINDOW)
