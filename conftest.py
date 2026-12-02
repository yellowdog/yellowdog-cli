import atexit
import contextlib
import io
import os
import sys
import tempfile
from pathlib import Path

import pytest
from cli_test_helpers import shell

# Strip pytest's own arguments, which the CLI's parser would otherwise
# misinterpret or refuse (file paths, -v). The command line is parsed when
# pytest_configure() builds what importing the CLI's modules once built (see
# _build_what_import_built()).
sys.argv = sys.argv[:1]


def pytest_addoption(parser):
    parser.addoption(
        "--run-demos",
        action="store_true",
        default=False,
        help="Run live demos",
    )
    parser.addoption(
        "--run-dryruns",
        action="store_true",
        default=False,
        help="Run demo dry-runs (requires ../python-examples-demos)",
    )
    parser.addoption(
        "--run-system",
        action="store_true",
        default=False,
        help="Run system tests against the live platform",
    )
    parser.addoption(
        "--run-live",
        action="store_true",
        default=False,
        help="Run the live system tests (tests/live/): real resources, real compute",
    )
    parser.addoption(
        "--run-crash-tests",
        action="store_true",
        default=False,
        help="On macOS, run the tests that crash a child interpreter on purpose",
    )
    parser.addoption(
        "--update-parser-snapshots",
        action="store_true",
        default=False,
        help="Regenerate tests/parser_snapshots.json from the command registry",
    )


def pytest_collection_modifyitems(config, items):
    # By marker, not by "name" in item.keywords: keywords also hold every test,
    # class, module and parameter name, so a parametrize ID such as "system"
    # would silently gate an ordinary test behind --run-system.

    if not config.getoption("--run-demos"):
        skipper = pytest.mark.skip(reason="Only run when '--run-demos' is given")
        for item in items:
            if item.get_closest_marker("demos"):
                item.add_marker(skipper)

    if not config.getoption("--run-dryruns"):
        skipper = pytest.mark.skip(reason="Only run when '--run-dryruns' is given")
        for item in items:
            if item.get_closest_marker("dryruns"):
                item.add_marker(skipper)

    if not config.getoption("--run-system"):
        skipper = pytest.mark.skip(reason="Only run when '--run-system' is given")
        for item in items:
            if item.get_closest_marker("system"):
                item.add_marker(skipper)

    if not config.getoption("--run-live"):
        skipper = pytest.mark.skip(reason="Only run when '--run-live' is given")
        for item in items:
            if item.get_closest_marker("live"):
                item.add_marker(skipper)

    # A deliberate crash puts up macOS's 'quit unexpectedly' dialog, since
    # Homebrew's Python runs as Python.app; elsewhere such tests always run
    if sys.platform == "darwin" and not config.getoption("--run-crash-tests"):
        skipper = pytest.mark.skip(
            reason="On macOS, only run when '--run-crash-tests' is given"
        )
        for item in items:
            if item.get_closest_marker("crashes"):
                item.add_marker(skipper)


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture
def cleanup():
    """
    Safety-net teardown fixture. Tests register cleanup commands by calling
    the yielded function; all are executed in reverse order after the test,
    regardless of whether it passed or failed.
    """
    cmds: list[str] = []
    yield cmds.append
    for cmd in reversed(cmds):
        shell(cmd)


@pytest.fixture(autouse=True)
def _fresh_json_results():
    """
    Start every test with nothing recorded for '--json' (utils/results.py).

    The action commands record every outcome whether or not '--json' is set,
    since recording is free without it, so a test that drives one leaves
    records behind in the module's global accumulator; a later test that
    prints its own JSON document under '--json' would then find them and
    raise. Imported lazily, so a test that never touches the CLI pays nothing.
    """
    if "yellowdog_cli.utils.results" in sys.modules:
        sys.modules["yellowdog_cli.utils.results"].reset_results()
    yield


@pytest.fixture(autouse=True)
def _fresh_failure_advice():
    """
    Start every test with no failure advice given (utils/failure_advice.py),
    which is said once per run.
    """
    if "yellowdog_cli.utils.failure_advice" in sys.modules:
        sys.modules["yellowdog_cli.utils.failure_advice"].reset_advice()
    yield


@pytest.fixture(scope="session")
def _schema_cache_root(tmp_path_factory):
    return tmp_path_factory.mktemp("schema-cache")


@pytest.fixture(autouse=True)
def _session_schema_cache(monkeypatch, _schema_cache_root):
    """
    Keep the compiled schema validators (specs/schema_cache.py) in a directory of
    the session's own rather than the system's temporary directory, so an
    in-process test neither reads a validator an earlier run left nor
    leaves one. Commands run as child processes still use the real one. No
    reporter is registered, and nothing counts as already reported, so a
    wrapped main() run by one test reports nothing into the next.
    """
    from yellowdog_cli.utils.specs import schema_cache

    monkeypatch.setattr(schema_cache, "_temp_root", lambda: _schema_cache_root)
    monkeypatch.setattr(schema_cache, "_reporter", None)
    monkeypatch.setattr(schema_cache, "_REPORTED", set())
    yield


@pytest.fixture(autouse=True)
def _output_settings_restored():
    """
    Leave the output settings (utils/output_settings.py) as each test found
    them: a command run through its wrapper configures them from the test's
    arguments, and a test may configure them itself.
    """
    from yellowdog_cli.utils import output_settings

    saved = output_settings.snapshot()
    yield
    output_settings.restore(saved)


@pytest.fixture(autouse=True)
def _no_real_proxy_auto_configuration(monkeypatch):
    """
    Fail a test that reaches pypac's real proxy auto-configuration, which
    consults the system's proxy settings and the network (WPAD) and on a CI
    runner can wait minutes on each call: it means the test's fake
    configuration left 'use_pac' unset, which a MagicMock reads as true. A
    test about PAC patches direct_http.pac_context itself, inside the test, so
    after this.
    """
    import pypac

    def refuse(*args, **kwargs):
        raise AssertionError(
            "proxy auto-configuration was attempted: give the test's"
            " configuration use_pac=False, or patch"
            " yellowdog_cli.utils.direct_http.pac_context in a test about PAC"
        )

    # pac_context_for_url() looks get_pac up in pypac.api, not the package
    monkeypatch.setattr(pypac, "get_pac", refuse)
    monkeypatch.setattr(pypac.api, "get_pac", refuse)


@pytest.fixture(autouse=True)
def _no_config_snapshot(monkeypatch):
    """
    Start every test with no configuration file snapshot (load_config's
    _CONFIG_AS_WRITTEN), so a wrapped main() run in-process does not warn
    of the violations in whatever config.toml the test process loaded at
    import -- the developer's own, in a checkout. Tests of the warnings set
    it themselves. Inert until load_config is imported.
    """
    module = sys.modules.get("yellowdog_cli.utils.load_config")
    if module is not None:
        monkeypatch.setattr(module, "_CONFIG_AS_WRITTEN", None)
    yield


@pytest.fixture(autouse=True)
def _gui_harness_guard():
    """
    Surface anything that happened inside a Qt callback.

    Dialogs armed with gui_harness.arm_modal() have their exec() called by the
    code under test, so the test never sees a return value. Without this, an
    assertion raised inside the queued interaction would be printed by Qt and
    discarded — leaving the test green — and a dialog that never closed would look
    like a slow test rather than a broken one.

    Autouse and repo-wide so no GUI test can forget it. Silently inert when PyQt6
    is not installed, which is also when there are no GUI tests to guard.
    """
    try:
        import gui_harness
    except (ImportError, pytest.skip.Exception):
        # ImportError: not running from the tests directory. Skipped: gui_harness
        # guards its own Qt import (see tests/qt_guard.py), so on a node where Qt
        # is unusable importing it raises Skipped rather than ImportError. This
        # fixture is autouse for the whole repo, so it must stay inert either way —
        # letting Skipped out of here would skip every test in the suite, GUI or not.
        yield
        return

    gui_harness.reset()
    yield
    gui_harness.check()


@pytest.fixture(autouse=True)
def _no_config_discovery(request, monkeypatch):
    """
    Keep Commander's config discovery out of the GUI unit tests.

    A YellowDogApp defers _set_config_file with singleShot(0), and that calls
    _parse_yd_config, which runs 'yd-variables' as a child process and blocks
    in a nested event loop until it finishes. So every test that constructs a
    window ran a real CLI invocation inside whichever event loop spun first —
    usually a dialog's exec(). Measured on this repo: 235 invocations across
    the Commander tests, 18 of their 21 seconds, and far worse on a small CI
    node. It also made them depend on an installed, working yd-variables, and
    on whatever namespace and tag the environment happened to supply.

    None of these tests are about discovery: they set _discovery.namespace/tag
    directly or call _discovery._set_placeholders. The stub is on
    ConfigDiscovery, the class, so it is in place before any window builds one.
    The ones that do exercise discovery itself opt out with
    @pytest.mark.real_config_parse — two in test_commander_shutdown.py, and the
    whole of test_commander_config_discovery.py, which overrides
    _yd_variables_command instead so that it still spawns no yd-variables.

    Returning False is what the real method returns when it cannot discover anything,
    which leaves the placeholders blank — the same state as a parse that found no
    namespace or tag.
    """
    if "qapp" not in request.fixturenames:
        return  # not a GUI test; nothing constructs a window
    if "real_config_parse" in request.keywords:
        return

    from yellowdog_cli.commander.config_discovery import ConfigDiscovery

    monkeypatch.setattr(
        ConfigDiscovery,
        "_parse_yd_config",
        lambda self, quiet=False, timeout_ms=None: False,
    )


@pytest.fixture(autouse=True)
def _no_launch_directory_config(request, monkeypatch, tmp_path):
    """
    Keep the CLI's default configuration file, and the directory last saved
    to, out of the GUI unit tests.

    Launched with no configuration named, Commander selects the one the CLI
    reads by default (_startup_config_file(): ./config.toml, else the user's
    own), so a window built in a test run from a directory holding a
    config.toml (a developer's checkout) would select it, and pass or fail
    by where the suite was run. Commander's 'default_config_file' names a
    file that does not exist instead; a test about the default itself puts
    the real one back (test_commander_session.py's no_config_of_its_own).
    """
    if "qapp" not in request.fixturenames:
        return

    from yellowdog_cli.commander import commander, file_dialogs

    monkeypatch.setattr(
        commander, "default_config_file", lambda: str(tmp_path / "no-config.toml")
    )
    # Nor a directory an earlier test saved to, which the process remembers
    monkeypatch.setattr(file_dialogs, "_last_save_directory", None)


# Qt's own file-dialog settings, which Commander deliberately does not read (it
# keeps its own; see file_dialogs.dialog_settings). Named here because the only code
# that cares is the fixtures below and the one case that proves they are ignored.
QT_SETTINGS_ORGANISATION = "QtProject"
QT_SIDEBAR_WIDTH_SETTING = "FileDialog/sidebarWidth"


@pytest.fixture(scope="session", autouse=True)
def _preserve_qt_sidebar_width():
    """
    Put the machine's own Qt sidebar width back after the test session.

    Qt persists the file dialog's sidebar width in shared user settings — a real
    plist or registry key, belonging to the user rather than to the test session —
    and writes it whenever one of these dialogs closes. Commander keeps its own
    (see commander_dialog_settings) and does not read Qt's, but a test still sets
    Qt's to prove exactly that, and none of them should leave it changed.

    Restored from atexit rather than from this fixture's teardown, because that is
    the last thing to run: the QApplication outlives every fixture (see qapp), and
    the stray write landed after a teardown-time restore.

    Inert without a usable Qt, since this is autouse for the whole repo.
    """
    try:
        from PyQt6.QtCore import QSettings
    except Exception:  # PyQt6 absent, or its Qt runtime libraries are
        yield
        return

    previous = QSettings(QSettings.Scope.UserScope, QT_SETTINGS_ORGANISATION).value(
        QT_SIDEBAR_WIDTH_SETTING
    )

    def restore():
        # A QSettings of its own each time: the one this fixture might have kept is
        # a deleted C++ object by the time the atexit handler runs.
        settings = QSettings(QSettings.Scope.UserScope, QT_SETTINGS_ORGANISATION)
        if previous is None:
            settings.remove(QT_SIDEBAR_WIDTH_SETTING)
        else:
            settings.setValue(QT_SIDEBAR_WIDTH_SETTING, previous)
        settings.sync()

    # Twice over: once here, and once from atexit in case anything writes the
    # setting after the last fixture has been torn down. The QApplication outlives
    # every fixture (see qapp), so a dialog of its own could still be closing.
    atexit.register(restore)
    yield
    restore()


@pytest.fixture
def qt_sidebar_width(_preserve_qt_sidebar_width):
    """
    Set what Qt has remembered for a file dialog's sidebar width: a width, or None
    for a machine that has never had one.

    Qt restores that width when a dialog is built, so the case that Commander's own
    preference wins needs to be able to say what Qt is restoring — and the cases
    that measure a stock dialog need it cleared, or they measure whatever this
    machine last happened to keep. Putting the user's own value back is
    _preserve_qt_sidebar_width's business.
    """
    from PyQt6.QtCore import QSettings

    settings = QSettings(QSettings.Scope.UserScope, QT_SETTINGS_ORGANISATION)

    def remember(width: int | None):
        if width is None:
            settings.remove(QT_SIDEBAR_WIDTH_SETTING)
        else:
            settings.setValue(QT_SIDEBAR_WIDTH_SETTING, width)
        settings.sync()

    return remember


@pytest.fixture(autouse=True)
def commander_dialog_settings(request, tmp_path_factory, monkeypatch):
    """
    Commander's own file-dialog preferences — the sidebar width and the view mode
    — kept in an ini file of this test's own, and returned so that a test can say
    what is already remembered.

    Autouse, and a seam rather than a snapshot: these live in real user settings,
    so a test that let them through would both read whatever the developer had
    chosen and write its own choice back over it. Empty unless a test fills it,
    which is the state Commander applies its defaults in.

    Yields None for a test with no Qt at all, which must not import PyQt6 here:
    this fixture is autouse for the whole repo.
    """
    if "qapp" not in request.fixturenames:
        return None

    from PyQt6.QtCore import QSettings

    from yellowdog_cli.commander import file_dialogs

    path = tmp_path_factory.mktemp("commander-settings") / "commander.ini"
    settings = QSettings(str(path), QSettings.Format.IniFormat)
    monkeypatch.setattr(file_dialogs, "dialog_settings", lambda: settings)
    return settings


@pytest.fixture(scope="session")
def qapp():
    """
    A single offscreen QApplication for Commander GUI tests. Skips (never
    errors) when the GUI cannot be initialised:
    - PyQt6 (the optional 'commander' extra) is not installed, or
    - PyQt6 is installed but its Qt runtime libraries are missing (e.g. a
      minimal headless node without libGL/xcb) so QtWidgets/QApplication fail.
    Offscreen mode means no window is shown and no display is required.
    """
    import os

    # QtWidgets is the submodule that pulls in the graphical runtime libs, so guard
    # on it rather than on the top-level 'PyQt6' package. Not importorskip: from
    # pytest 9.1 that skips only on ModuleNotFoundError, so a missing libGL — an
    # ImportError but not a ModuleNotFoundError — would error instead of skipping.
    try:
        from PyQt6.QtWidgets import QApplication
    except ImportError as exc:
        pytest.skip(f"Qt is unavailable: {exc}")

    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

    try:
        return QApplication.instance() or QApplication([])
    except Exception as exc:  # Qt platform plugin / runtime libs unavailable
        pytest.skip(f"Qt platform unavailable: {exc}")


@pytest.fixture(autouse=True)
def _commander_windows_shut_down(request):
    """
    Shut down and close every Commander window a GUI test leaves open.

    A window left open keeps its timers (discovery's retry and the debounced
    rediscovery a namespace or tag edit starts) and its child processes, and
    the QApplication is the session's: they would fire inside a later test's
    event loop on the same worker, running 'yd variables' there, which is how a
    worker crashes or hangs long after the test that made the window passed.
    """
    yield
    if "qapp" not in request.fixturenames:
        return

    try:
        from PyQt6.QtWidgets import QApplication

        from yellowdog_cli.commander.commander import YellowDogApp
    except ImportError:
        return  # qapp skipped the test: there is no Qt, so no window

    application = QApplication.instance()
    if application is None:
        return
    for widget in application.topLevelWidgets():
        if isinstance(widget, YellowDogApp):
            widget.shutdown()
            widget.close()
    application.processEvents()


@pytest.fixture(scope="session")
def run_id() -> str:
    """
    The run-unique suffix every corpus resource name carries.

    Also registers a belt-and-braces atexit sweep: a live test's in-process
    teardown (the 'cleanup' fixture, or a try/finally) does not run at all if
    the process is killed rather than exiting normally, and this fixture backs
    tests against a production account. Sweeping every live corpus file with
    'yd-remove' is safe to do speculatively -- remove_resources() (remove.py)
    reports a resource it can't find and moves on to the next one rather than
    raising, the same tolerance create_resources() has for a resource it can't
    create (see resource_live.KNOWN_PARTIAL_FAILURES) -- so a file with nothing
    left to remove, or nothing ever created from it in the first place, costs
    one wasted subprocess call and nothing else.

    Changes into each file's own parent directory before invoking 'yd-remove',
    the way resource_corpus.load_corpus_file() does for the in-process loader, and
    restores the original directory afterwards regardless of outcome. Without
    this, 'yd-remove' runs as a subprocess from pytest's own working directory
    (the repo root): eight of the ten live corpus files start with
    "local base = import 'lib/base.libsonnet';", which cannot resolve from there
    ("couldn't open import ... no match locally or in the Jsonnet library
    paths"), so the sweep would silently fail to even load those files, let
    alone remove anything from them. yd()/shell() never raises on a non-zero
    exit, so that failure would not surface anywhere -- it would just be a sweep
    that never ran, for 8 of the 10 files it exists to protect. (The two
    exceptions are keyrings.jsonnet and namespace-policy.jsonnet, neither of
    which imports anything; the chdir is applied uniformly to every file
    regardless, so those two just get harmlessly redundant treatment.)
    """
    import atexit
    import os

    import resource_corpus
    import resource_live

    def _remove_everything_this_run_might_have_created() -> None:
        original_cwd = os.getcwd()
        for path in resource_corpus.live_corpus_files():
            # live_corpus_files() already yields absolute paths (CORPUS_DIR is
            # built from Path(__file__).parent); .resolve() here is just belt
            # and braces against that ever changing, not a real relative-path
            # fixup.
            resolved = path.resolve()
            try:
                os.chdir(resolved.parent)
                # '-M' (--match-allowances-by-description): without it,
                # remove_allowance() (remove.py) only warns and removes nothing
                # for an Allowance (see resource_live.LIVE_ONLY_EXCLUSIONS'
                # sibling in test_system_resources.py, _remove_args()) --
                # harmless for every other live corpus file, which has no
                # Allowance to match, but required for allowances.jsonnet to be
                # genuinely swept rather than merely attempted.
                resource_live.yd("yd-remove", "-y", "-M", str(resolved))
            finally:
                os.chdir(original_cwd)

    atexit.register(_remove_everything_this_run_might_have_created)
    return resource_live.run_id()


@pytest.fixture(scope="session")
def live_namespace() -> str:
    """
    Ensure the single test namespace exists, and leave it there: the platform will
    not delete a namespace that has ever been populated. create_namespace treats an
    existing namespace as a warning, so this is idempotent.
    """
    import os

    import resource_corpus
    import resource_live

    result = resource_live.yd(
        "yd-create", str(resource_corpus.CORPUS_DIR / "namespace.jsonnet")
    )
    if result.exit_code != 0:
        # This is the first thing every live test touches, so it is where a
        # missing prerequisite surfaces -- and "could not create the test
        # namespace" on its own sent people looking in the wrong place. Name the
        # likely cause, and show what the command said: creating a namespace
        # prints no secret, so its output is safe to quote.
        missing = [name for name in ("YD_KEY", "YD_SECRET") if not os.environ.get(name)]
        if missing:
            cause = (
                f"{' and '.join(missing)} {'is' if len(missing) == 1 else 'are'} not"
                " set in the environment, which is where the live tests take"
                " credentials from -- and deliberately the only place, so nothing is"
                f" fabricated for a run that touches the platform."
                f" Set {'it' if len(missing) == 1 else 'them'} (plus YD_URL for a"
                " non-default platform) and try again."
            )
        else:
            cause = (
                "Credentials are set in the environment, so this is something else --"
                " the account may lack permission to create a namespace, or the"
                " platform may be unreachable."
            )
        # The CLI reports errors on stderr, so quote that first; stdout carries
        # only progress notes. Creating a namespace prints no secret either way,
        # so quoting the command's output here is safe.
        said = (result.stderr or "").strip() or (result.stdout or "").strip()
        raise AssertionError(
            f"Could not create the test namespace. {cause}\n'yd-create' said:\n{said}"
        )
    return resource_corpus.dummy_variables()["namespace"]


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def yd_list_row_matches(stdout: str, name: str, status: str) -> bool:
    """
    Return True if any line of ``yd-list`` tabular output contains both
    ``name`` and ``status`` on the same row.

    Useful for asserting that a named resource is in a particular state,
    e.g. ``yd_list_row_matches(result.stdout, "my-pool", "RUNNING")``.
    """
    return any(name in line and status in line for line in stdout.splitlines())


# ---------------------------------------------------------------------------
# pytest configuration
# ---------------------------------------------------------------------------


_dummy_credentials_used = False


def _build_what_import_built(config) -> None:
    """
    Build what importing the CLI's modules once built, before any test module
    is imported: the command line (pytest's stripped), the configuration and
    the wrapper's CONFIG_COMMON (see yellowdog_cli/utils/lazy.py). The tests
    were written against that; left to first use, the command line would be
    parsed with whatever sys.argv a test had set at the time, and the
    configuration loaded part-way through a test that had patched it. A
    machine with no configuration gets dummy credentials first, as below.
    """
    # With stdout and stderr redirected to plain buffers. printing.py builds
    # its consoles as it is imported, and Rich decides then, from whether
    # stdout is a terminal, whether they colour their output; this runs before
    # pytest captures anything, so in a terminal every console would colour,
    # and every test reading what was printed would find escape codes in it
    # (it passed through a pipe, which is how it went unseen). Whatever is
    # printed meanwhile is passed on afterwards.
    out, err = io.StringIO(), io.StringIO()
    try:
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            import yellowdog_cli.utils.printing  # noqa: F401
            from yellowdog_cli.utils import wrapper
            from yellowdog_cli.utils.args import ARGS_PARSER
            from yellowdog_cli.utils.lazy import value
            from yellowdog_cli.utils.output_settings import configure_output

            value(ARGS_PARSER)
            configure_output(ARGS_PARSER)
            _supply_dummy_credentials_if_unconfigured(config)
            value(wrapper.CONFIG_COMMON)
    finally:
        sys.stdout.write(out.getvalue())
        sys.stderr.write(err.getvalue())


def _supply_dummy_credentials_if_unconfigured(config) -> None:
    """
    Let the default tests run on a machine with no YellowDog configuration.

    Building the wrapper's CONFIG_COMMON, which _build_what_import_built() does
    before collection, reports a missing key or secret and exits. That would
    surface as a pytest INTERNALERROR with no tests run at all, even though the
    default tests never contact the platform. (Only key and secret bite:
    namespace and tag already fall back to defaults.)

    Whether configuration exists is decided by asking the real loader, not by
    guessing: credentials can come from the environment under either of two names, a
    config.toml, an importCommon indirection inside it, or a .env somewhere above the
    working directory. If the load succeeds, nothing is touched — an environment
    variable outranks both config.toml and .env, so a dummy set over a working
    credential would shadow it.

    Never substituted for a run that talks to the platform through the CLI's own
    configuration: those need real credentials, and 'auth failed' hours later is a
    worse answer than the CLI's own 'Missing configuration data' now. '--run-system'
    has had its own set by _use_system_test_credentials() before this runs, and
    '--run-live' is not one: the live suite gives 'yd' its credentials itself,
    from its own configuration, so it may run where the CLI has none.
    """
    global _dummy_credentials_used

    import os

    from yellowdog_cli.utils.settings import YD_KEY, YD_SECRET

    if any(config.getoption(flag) for flag in ("--run-system", "--run-demos")):
        return
    if _configuration_loads_cleanly():
        return

    os.environ[YD_KEY] = "dummy-key-for-tests"
    os.environ[YD_SECRET] = "dummy-secret-for-tests"
    _dummy_credentials_used = True


def _configuration_loads_cleanly() -> bool:
    """
    Whether this machine has a configuration a yd-* command can load, asked
    of the loader itself. Its output is discarded: on failure the CLI prints
    an error that is about to be made irrelevant by the fallback, and on
    success it prints notes about where the configuration came from that
    would otherwise appear twice. A load that exits is tried again on next
    use, so the fallback's credentials are the ones then used.
    """
    from contextlib import redirect_stderr, redirect_stdout
    from io import StringIO

    from yellowdog_cli.utils import load_config, wrapper
    from yellowdog_cli.utils.args import ARGS_PARSER
    from yellowdog_cli.utils.lazy import value

    discard = StringIO()
    try:
        with redirect_stdout(discard), redirect_stderr(discard):
            load_config.ensure_config_loaded(ARGS_PARSER)
            value(wrapper.CONFIG_COMMON)
    except SystemExit:
        return False
    return True


def pytest_report_header(config):
    if _dummy_credentials_used:
        return (
            "yellowdog: no usable configuration found, so a dummy key/secret is in"
            " use; the default tests do not contact the platform"
        )
    return None


def pytest_configure(config):
    _use_system_test_credentials(config)
    # No test's Tab completion may reach the Platform: a test of the lookups
    # stands its own in and clears this, and every child process inherits it
    os.environ["YD_COMPLETION_LOOKUPS"] = "off"
    # Nor read the developer's own configuration file (~/.config/yellowdog/
    # config.toml), which a command reads when its directory has none: a
    # directory of the session's own, empty, in its place, which every child
    # process inherits; a test of that file sets its own
    os.environ["XDG_CONFIG_HOME"] = tempfile.mkdtemp(prefix="yd-tests-xdg-")
    # Nor keep anything in the developer's own cache directory (yd usage's
    # reports): one of the session's own, which a test may replace with its
    # own, and which every child process inherits
    os.environ["XDG_CACHE_HOME"] = tempfile.mkdtemp(prefix="yd-tests-xdg-cache-")
    _build_what_import_built(config)
    config.addinivalue_line(
        "markers", "demos: mark test to run only when '--run-demos' is specified"
    )
    config.addinivalue_line(
        "markers", "dryruns: mark test to run only when '--run-dryruns' is specified"
    )
    config.addinivalue_line(
        "markers",
        "system: mark test to run only when '--run-system' is specified",
    )
    config.addinivalue_line(
        "markers",
        "live: mark test to run only when '--run-live' is specified",
    )
    config.addinivalue_line(
        "markers",
        "crashes: crashes a child interpreter on purpose; on macOS, run only when"
        " '--run-crash-tests' is specified",
    )
    config.addinivalue_line(
        "markers",
        "real_config_parse: keep Commander's real _parse_yd_config, which runs"
        " 'yd-variables' (see the '_no_config_discovery' fixture)",
    )
    _register_live_session(config)


def _use_system_test_credentials(config, environ=None) -> None:
    """
    Under '--run-system', the Platform's key, secret and URL from the live
    system tests' configuration (tests/live/harness/config.py: [platform] in
    YDST_CONFIG or ~/.config/yellowdog/system-tests.toml, or YDST_PLATFORM_*),
    in place of whatever the shell had, so that every test talking to the
    Platform, and every 'yd' it starts, does so as the one Application. Set
    before the CLI's configuration is loaded, which reads them; a URL the
    configuration does not give is unset, so the shell's cannot stand in for
    it. A missing key or secret stops the session, naming the problems.
    """
    if not config.getoption("--run-system"):
        return
    environ = os.environ if environ is None else environ
    _live_harness_importable()
    from harness.config import (
        PLATFORM_VARIABLES,
        LiveConfigError,
        platform_environment,
    )

    try:
        credentials = platform_environment(environ)
    except LiveConfigError as error:
        raise pytest.UsageError(
            f"--run-system needs its credentials: {error}"
        ) from error
    for variable in PLATFORM_VARIABLES.values():
        environ.pop(variable, None)
    environ.update(credentials)


def _live_harness_importable() -> None:
    """
    tests/live on sys.path, for its harness and live_session.
    """
    live = str(Path(__file__).resolve().parent / "tests" / "live")
    if live not in sys.path:
        sys.path.insert(0, live)


def _register_live_session(config) -> None:
    """
    Under '--run-live', the plugin that owns the live run (tests/live/
    live_session.py). It is registered here, not in tests/live/conftest.py,
    because an xdist controller never collects and so never loads that.
    """
    if not config.getoption("--run-live"):
        return
    _live_harness_importable()
    from live_session import PLUGIN_NAME, LiveSession

    session = LiveSession(config)
    config.pluginmanager.register(session, PLUGIN_NAME)
    session.configure()
