"""
A command line written for someone to paste into their shell: quoted for a
POSIX shell, or on Windows with double quotes, since cmd.exe does not read
single quotes as quoting ('2026-10-01 00:00 UTC' would arrive as three
words). Double quotes serve PowerShell too. Stdlib only.
"""

import re
import shlex
import sys

# What cmd.exe reads itself outside double quotes: a word holding one is
# quoted, as is one holding a space or a quote
_CMD_SPECIAL = frozenset('&|<>^()%!"')


def shell_command(words: list[str], windows: bool | None = None) -> str:
    """
    The words as one command line for the platform's shell ('windows' None:
    the platform this runs on).
    """
    if windows is None:
        windows = sys.platform == "win32"
    quote = _windows_quoted if windows else shlex.quote
    return " ".join(quote(word) for word in words)


def _windows_quoted(word: str) -> str:
    """
    A word as a Windows program reads it back from its command line (the
    Microsoft C runtime's rules): as it is where it needs no quoting, else
    in double quotes, a quote inside escaped and the backslashes before a
    quote, or before the closing one, doubled.
    """
    if word and not any(char.isspace() or char in _CMD_SPECIAL for char in word):
        return word
    escaped = re.sub(r'(\\*)"', r'\1\1\\"', word)
    escaped = re.sub(r"(\\+)$", r"\1\1", escaped)
    return f'"{escaped}"'
