"""
Path helpers with no dependencies beyond the standard library (and
settings.py's names), so that anything -- the configuration loader at
import, Commander -- can use them.
"""

import os
import sys
from os.path import abspath, dirname, expanduser, isfile, join, normcase, relpath

from yellowdog_cli.utils.settings import (
    CONFIG_FILE_NAME,
    LOCAL_APP_DATA,
    USER_CACHE_DIRECTORY,
    USER_CONFIG_DIRECTORY,
    XDG_CACHE_HOME,
    XDG_CONFIG_HOME,
)

# The YellowDog dog in YellowDog yellow (#FAB842), which reads on the light and
# the dark window alike, so one image serves both: Commander's windows show
# it, and the usage PDF report heads its pages with it
BRANDING_IMAGE = join(
    dirname(dirname(abspath(__file__))), "commander", "images", "IconYellowDog.svg"
)


def relative_if_possible(path: str) -> str:
    """
    The path relative to the current directory, which reads better in the
    messages that name it; or, where there is no relative path to it -- on
    Windows, a file on another drive, where relpath() raises ValueError --
    the absolute path, which still names it correctly from anywhere.
    """
    try:
        return relpath(path)
    except ValueError:
        return abspath(path)


def user_config_file() -> str:
    """
    The user's own configuration file, whether or not it exists.
    """
    base = os.environ.get(XDG_CONFIG_HOME) or join(expanduser("~"), ".config")
    return join(base, USER_CONFIG_DIRECTORY, CONFIG_FILE_NAME)


def user_cache_directory() -> str:
    """
    The user's cache directory for the CLI, whether or not it exists:
    USER_CACHE_DIRECTORY under $XDG_CACHE_HOME where it is set, on any
    platform, else under the platform's own place for caches, which its
    cleaning of temporary files never reaches.
    """
    base = os.environ.get(XDG_CACHE_HOME)
    if base:
        return join(base, USER_CACHE_DIRECTORY)
    if sys.platform == "darwin":
        return join(expanduser("~"), "Library", "Caches", USER_CACHE_DIRECTORY)
    if sys.platform == "win32":
        local = os.environ.get(LOCAL_APP_DATA) or join(
            expanduser("~"), "AppData", "Local"
        )
        return join(local, USER_CACHE_DIRECTORY, "Cache")
    return join(expanduser("~"), ".cache", USER_CACHE_DIRECTORY)


def default_config_file() -> str:
    """
    The configuration file read when '--config' names none: config.toml in
    the current directory, else the user's own if there is one, else
    config.toml, which does not exist.
    """
    if isfile(CONFIG_FILE_NAME):
        return CONFIG_FILE_NAME
    user_file = user_config_file()
    return user_file if isfile(user_file) else CONFIG_FILE_NAME


def is_user_config_file(path: str) -> bool:
    """
    Whether 'path' is the user's own configuration file, compared as the
    platform compares paths (normcase(): on Windows, case ignored and either
    slash taken).
    """
    return normcase(abspath(path)) == normcase(abspath(user_config_file()))
