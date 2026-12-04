"""
Command-construction ("contract") tests for the Commander GUI: each action must
translate into the correct yd-* command and arguments. The app is built
offscreen and _run_command_in_subprocess is stubbed to capture the command
instead of spawning a process, so no yd-* command is actually run.
"""

import os
import subprocess
import sys
from os.path import abspath, dirname, join, realpath

import pytest
import qt_guard

qt_guard.require_qt()

import yellowdog_cli.commander.command_running as command_running_module
from yellowdog_cli.commander.commander import YellowDogApp
from yellowdog_cli.commander.host import cli_program
from yellowdog_cli.commander.results_panel import NO_OBJECT_PATH, RESULTS_DIR
from yellowdog_cli.commander.selection import Confirmation, EntitySummary, ObjectSummary
from yellowdog_cli.commander.startup import StartupSettings
from yellowdog_cli.commander.window_base import (
    NO_FORMAT_UNDECORATED_YD_COMMANDS,
    UNDECORATED_YD_COMMANDS,
)
from yellowdog_cli.utils.command_registry import (
    COMMANDS,
    NAMESPACE,
    PROPERTY,
    TAG,
    VARIABLE,
)


@pytest.fixture
def window(qapp):
    window = YellowDogApp()
    yield window
    # Its timers stopped and children ended, so nothing of it runs in a
    # later test's event loop
    window.shutdown()
    window.close()


@pytest.fixture
def captured(window, monkeypatch):
    """
    Capture (command, args) that an action would run, without spawning it.
    """
    calls: list[tuple[str, list[str]]] = []
    monkeypatch.setattr(
        window,
        "_run_command_in_subprocess",
        lambda command, args, **kwargs: calls.append((command, args)),
    )
    return calls


# --- Config-source helpers ---------------------------------------------------


def test_config_source_args_no_config(window):
    window._config_file = None
    assert window._config_source_args() == ["--nc"]


def test_config_source_args_with_config(window):
    window._config_file = "some/dir/config.toml"
    assert window._config_source_args() == ["-c", "config.toml"]


def test_working_dir_no_config(window):
    window._config_file = None
    assert window._working_dir() == os.getcwd()


def test_working_dir_with_config(window):
    window._config_file = "some/dir/config.toml"
    assert window._working_dir() == os.path.dirname(
        os.path.abspath("some/dir/config.toml")
    )


# --- Submit Work Requirement -------------------------------------------------


def test_submit_default_follows_progress(window, captured):
    # "Follow Progress" is checked by default (set in __init__),
    # so a fresh submit follows progress.
    window._submit_work_requirement_action()
    assert captured == [("yd workrequirement submit", ["-f"])]


def test_submit_no_follow_no_dry_run(window, captured):
    window.follow_progress.setChecked(False)
    window._submit_work_requirement_action()
    assert captured == [("yd workrequirement submit", [])]


def test_submit_with_wr_file_dry_run_and_extra_options(window, captured):
    window._wr_file = "wr.json"
    window.dry_run.setChecked(True)
    window.wr_submit_options.setPlainText("--foo bar")
    window._submit_work_requirement_action()
    assert captured == [
        ("yd workrequirement submit", ["-r", "wr.json", "-D", "--foo", "bar"])
    ]


def test_extra_options_are_split_with_quoting(window, captured):
    window.follow_progress.setChecked(False)
    window.wr_submit_options.setPlainText(
        """--property 'workRequirement.workerTags=["a", "b"]'"""
    )
    window._submit_work_requirement_action()
    assert captured == [
        (
            "yd workrequirement submit",
            ["--property", 'workRequirement.workerTags=["a", "b"]'],
        )
    ]


def test_unbalanced_extra_options_refuse_the_submission(window, captured):
    window.log_output.setPlainText("")
    window.wr_submit_options.setPlainText("--property 'workRequirement.name=x")
    window._submit_work_requirement_action()
    assert captured == []
    assert "Cannot use the Extra Options field" in window.log_output.toPlainText()


def test_unbalanced_extra_options_refuse_the_provisioning(window, captured):
    window.wp_provision_options.setPlainText('--property "workerPool.name=x')
    window._create_worker_pool_action()
    assert captured == []
    assert "Cannot use the Extra Options field" in window.log_output.toPlainText()


def test_provision_extra_options_are_split_with_quoting(window, captured):
    window.follow_worker_pool.setChecked(False)
    window.wp_provision_options.setPlainText("""--property 'workerPool.name=a b'""")
    window._create_worker_pool_action()
    assert captured == [
        ("yd workerpool provision", ["--property", "workerPool.name=a b"])
    ]


def test_submit_follow_only_when_not_dry_run(window, captured):
    window.follow_progress.setChecked(True)
    window.dry_run.setChecked(True)
    window._submit_work_requirement_action()
    # Dry-run wins: -D present, -f suppressed.
    assert captured == [("yd workrequirement submit", ["-D"])]


def test_submit_follow(window, captured):
    window.follow_progress.setChecked(True)
    window._submit_work_requirement_action()
    assert captured == [("yd workrequirement submit", ["-f"])]


# --- Selected definition files and the command's working directory -----------
# Commands run in the config file's directory, not Commander's own, so a path
# stored relative to the launch directory resolves to nothing once handed over.


def selected_definition(window, monkeypatch, tmp_path, name: str):
    """
    Select a definition file that sits beside a config file in a directory which
    is deliberately not Commander's own, and return its path.
    """
    config_dir = tmp_path / "demos" / "bash"
    config_dir.mkdir(parents=True)
    (config_dir / "config.toml").write_text("")
    definition = config_dir / name
    definition.write_text('{"workRequirement": {}}\n')

    window._config_file = str(config_dir / "config.toml")
    monkeypatch.setattr(
        window._file_dialogs, "select_file", lambda **kwargs: str(definition)
    )
    return definition


def handed_over(window, captured, flag: str) -> str:
    """
    Where the path given after 'flag' actually lands, resolved the way the child
    process resolves it: from the working directory the command is run in.
    """
    assert len(captured) == 1, f"expected one command, got {captured}"
    _, args = captured[0]
    assert flag in args, f"{flag} missing from {args}"
    return realpath(join(window._working_dir(), args[args.index(flag) + 1]))


def test_a_selected_work_requirement_reaches_yd_submit(
    window, captured, monkeypatch, tmp_path
):
    definition = selected_definition(
        window, monkeypatch, tmp_path, "bash_with_args.json"
    )

    window._select_work_requirement_action()
    window._submit_work_requirement_action()

    assert handed_over(window, captured, "-r") == realpath(str(definition))


def test_a_selected_worker_pool_reaches_yd_provision(
    window, captured, monkeypatch, tmp_path
):
    definition = selected_definition(window, monkeypatch, tmp_path, "worker_pool.json")

    window._select_worker_pool_action()
    window._create_worker_pool_action()

    assert handed_over(window, captured, "-p") == realpath(str(definition))


def test_a_selected_work_requirement_can_still_be_read_by_commander_itself(
    window, monkeypatch, tmp_path
):
    # The other consumer of the stored path: Show reads the file in Commander's
    # own process, whose directory is not the one commands run in. Whatever is
    # stored has to work for both, which a config-dir-relative path would not.
    definition = selected_definition(
        window, monkeypatch, tmp_path, "bash_with_args.json"
    )

    window._select_work_requirement_action()
    window._show_wr_json_action()

    (viewer,) = window._file_viewers.values()
    assert viewer.text.toPlainText() == definition.read_text(encoding="utf-8")


@pytest.mark.parametrize("unreadable", ["not UTF-8", "gone"])
@pytest.mark.parametrize(
    "action, attribute, description",
    [
        ("_show_wr_json_action", "_wr_file", "Work Requirement file"),
        ("_show_wp_json_action", "_wp_file", "Worker Pool file"),
        ("_show_config_action", "_config_file", "configuration file"),
    ],
)
def test_a_file_show_cannot_read_is_reported_not_raised(
    window, monkeypatch, tmp_path, action, attribute, description, unreadable
):
    # Raised from a button's slot, the error would abort the application
    path = tmp_path / "file.json"
    if unreadable == "not UTF-8":
        path.write_bytes('{"name": "café"}'.encode("latin-1"))
    setattr(window, attribute, str(path))
    monkeypatch.setattr(window, "_check_config_file", lambda: True)
    logged: list[str] = []
    monkeypatch.setattr(
        window._output, "log", lambda text, **kwargs: logged.append(text)
    )

    getattr(window, action)()

    assert len(logged) == 1
    assert logged[0].startswith(f"Cannot open {description} '{path}': ")


# --- Provision Worker Pool ---------------------------------------------------


POOL_ID = "ydid:wrkrpool:000000:aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa"


@pytest.fixture
def provisioned(window, monkeypatch):
    """
    Capture (command, args, on_worker_pool) that an action would run.
    """
    calls: list[tuple] = []
    monkeypatch.setattr(
        window,
        "_run_command_in_subprocess",
        lambda command, args, on_worker_pool=None, **kwargs: calls.append(
            (command, args, on_worker_pool)
        ),
    )
    return calls


def test_provision_default_follows(window, captured):
    # Panel 3's "Follow Progress" is checked by default (set in __init__); the
    # provision follows the pool, and its Compute Requirement is followed by
    # a process of its own
    window._create_worker_pool_action()
    assert captured == [("yd workerpool provision", ["-f"])]


def test_provision_follows_each_pools_compute_requirement_apart(window, provisioned):
    window._create_worker_pool_action()
    [(command, args, on_worker_pool)] = provisioned
    assert (command, args) == ("yd workerpool provision", ["-f"])
    assert on_worker_pool is not None
    on_worker_pool(POOL_ID)
    assert provisioned[1][:2] == ("yd follow", ["--compute-requirements", POOL_ID])


@pytest.mark.parametrize("dry_run", [False, True])
def test_provision_unfollowed_follows_no_compute_requirement(
    window, provisioned, dry_run
):
    window.follow_worker_pool.setChecked(False)
    window.dry_run_worker_pool.setChecked(dry_run)
    window._create_worker_pool_action()
    assert provisioned[0][2] is None


def test_a_run_reports_each_worker_pool_it_prints_once(window):
    seen: list[str] = []
    code = f"print('Provisioned {POOL_ID}'); print('event {POOL_ID}')"
    window._run_command_in_subprocess(
        sys.executable, ["-c", code], yd_command=False, on_worker_pool=seen.append
    )
    process = window._processes[-1]
    assert process.waitForFinished(10_000)
    from PyQt6.QtTest import QTest

    QTest.qWait(50)
    assert seen == [POOL_ID]


def test_provision_no_follow(window, captured):
    window.follow_worker_pool.setChecked(False)
    window._create_worker_pool_action()
    assert captured == [("yd workerpool provision", [])]


def test_provision_with_wp_file_and_follow(window, captured):
    window._wp_file = "wp.json"
    window.follow_worker_pool.setChecked(True)
    window._create_worker_pool_action()
    assert captured == [("yd workerpool provision", ["-p", "wp.json", "-f"])]


def test_provision_dry_run(window, captured):
    window.dry_run_worker_pool.setChecked(True)
    window._create_worker_pool_action()
    assert captured == [("yd workerpool provision", ["-D"])]


# --- Destructive-action confirmations ----------------------------------------


def test_destructive_action_runs_when_confirmed(window, captured, monkeypatch):
    entity = EntitySummary(id="ydid:x:1", name="x", status="RUNNING")
    monkeypatch.setattr(
        window, "_capture_dry_run_summaries", lambda command, extra_args=None: [entity]
    )
    monkeypatch.setattr(
        window,
        "_confirm_destructive",
        lambda *a, **k: Confirmation(proceed=True, handles=[entity.id]),
    )
    for method, command, args in [
        (
            "_cancel_work_requirements_action",
            "yd workrequirement cancel",
            ["-y", "ydid:x:1"],
        ),
        (
            "_cancel_and_abort_work_requirements",
            "yd workrequirement cancel",
            ["-ay", "ydid:x:1"],
        ),
        (
            "_shutdown_all_worker_pools_action",
            "yd workerpool shutdown",
            ["-y", "ydid:x:1"],
        ),
        (
            "_terminate_all_compute_requirements_action",
            "yd computerequirement terminate",
            ["-y", "ydid:x:1"],
        ),
    ]:
        captured.clear()
        getattr(window, method)()
        assert captured == [(command, args)]


def test_name_glob_appended_on_confirmation_bypass(window, captured):
    window._skip_confirmations = {"terminate"}
    window.name_glob_override.setPlainText("cr-*")
    window._terminate_all_compute_requirements_action()
    assert captured == [("yd computerequirement terminate", ["-y", "cr-*"])]


def test_empty_name_glob_adds_no_positional(window, captured, monkeypatch):
    # A blank/whitespace-only Name field leaves the enumeration unfiltered.
    entity = EntitySummary(id="ydid:x:1", name="m", status="RUNNING")
    seen: list = []
    monkeypatch.setattr(
        window,
        "_capture_dry_run_summaries",
        lambda command, extra_args=None: seen.append(extra_args) or [entity],
    )
    monkeypatch.setattr(
        window,
        "_confirm_destructive",
        lambda *a, **k: Confirmation(proceed=True, handles=[entity.id]),
    )
    window.name_glob_override.setPlainText("   ")
    window._cancel_work_requirements_action()
    assert seen == [[]]
    assert captured == [("yd workrequirement cancel", ["-y", "ydid:x:1"])]


@pytest.mark.parametrize(
    "method, listed_with",
    [
        ("_cancel_work_requirements_action", []),
        # Listed by 'yd workrequirement cancel -D' without '--abort', it would
        # leave out a Work Requirement already CANCELLING, the very kind Cancel
        # & Abort is for once Cancel has run, and find nothing to abort
        ("_cancel_and_abort_work_requirements", ["--abort"]),
    ],
)
def test_the_listing_asks_what_the_action_will_do(
    window, captured, monkeypatch, method, listed_with
):
    seen: list = []
    monkeypatch.setattr(
        window,
        "_capture_dry_run_summaries",
        lambda command, extra_args=None: seen.append(extra_args) or [],
    )
    getattr(window, method)()
    assert seen == [listed_with]


def test_destructive_action_declined_does_not_run(window, captured, monkeypatch):
    entity = EntitySummary(id="ydid:x:1", name="x", status="RUNNING")
    monkeypatch.setattr(
        window, "_capture_dry_run_summaries", lambda command, extra_args=None: [entity]
    )
    monkeypatch.setattr(
        window,
        "_confirm_destructive",
        lambda *a, **k: Confirmation(proceed=False, handles=None),
    )
    for method in (
        "_cancel_work_requirements_action",
        "_cancel_and_abort_work_requirements",
        "_shutdown_all_worker_pools_action",
        "_terminate_all_compute_requirements_action",
    ):
        getattr(window, method)()
    assert captured == []


def test_destructive_empty_set_logs_and_skips(window, captured, monkeypatch):
    monkeypatch.setattr(
        window, "_capture_dry_run_summaries", lambda command, extra_args=None: []
    )
    window.log_output.setPlainText("")
    window._terminate_all_compute_requirements_action()
    assert captured == []
    assert "No matching Compute Requirements" in window.log_output.toPlainText()


def test_destructive_logs_status_before_lookup(window, captured, monkeypatch):
    # A status line is logged before the (blocking) enumeration so the GUI does
    # not read as frozen during the lookup.
    logged: list[str] = []
    monkeypatch.setattr(
        window,
        "_capture_dry_run_summaries",
        lambda command, extra_args=None: (
            logged.append("looked-up")
            or [EntitySummary(id="ydid:x:1", name="cr-1", status="RUNNING")]
        ),
    )
    monkeypatch.setattr(
        window,
        "_confirm_destructive",
        lambda *a, **k: Confirmation(proceed=True, handles=["ydid:x:1"]),
    )
    window.log_output.setPlainText("")
    window._terminate_all_compute_requirements_action()
    assert "Checking which Compute Requirements would be affected" in (
        window.log_output.toPlainText()
    )
    assert logged == ["looked-up"]  # enumeration did run


def test_destructive_confirmation_body_reflects_name_glob(
    window, captured, monkeypatch
):
    # With a Name pattern set, the confirmation body describes the glob scope,
    # not the tag scope.
    monkeypatch.setattr(
        window,
        "_capture_dry_run_summaries",
        lambda command, extra_args=None: [
            EntitySummary(id="ydid:x:1", name="cr-1", status="RUNNING")
        ],
    )
    calls = []
    monkeypatch.setattr(
        window,
        "_confirm_destructive",
        lambda action_key, title, body, names=None, rows=None: (
            calls.append(body) or Confirmation(proceed=True, handles=["ydid:x:1"])
        ),
    )
    window._discovery.namespace, window._discovery.tag = "yd-demo", "pyex"
    window.name_glob_override.setPlainText("ci-*")
    window._terminate_all_compute_requirements_action()
    body = calls[0]
    assert "matching name pattern 'ci-*'" in body
    assert "in namespace 'yd-demo'" in body
    assert "with tags including" not in body


def test_destructive_enumeration_failure_falls_back_to_scope(
    window, captured, monkeypatch
):
    monkeypatch.setattr(
        window, "_capture_dry_run_summaries", lambda command, extra_args=None: None
    )
    calls = []
    monkeypatch.setattr(
        window,
        "_confirm_destructive",
        lambda action_key, title, body, names=None, rows=None: (
            calls.append((body, rows)) or Confirmation(proceed=True, handles=None)
        ),
    )
    window._terminate_all_compute_requirements_action()
    assert captured == [("yd computerequirement terminate", ["-y"])]
    body, entities = calls[0]
    assert "Terminating Compute Requirements" in body
    assert entities is None  # scope-level fallback lists nothing


def test_build_destructive_dialog_without_rows_has_no_listing(window):
    # Object deletion uses the same selectable 'rows' listing as every other
    # destructive action, so 'rows=None' (nothing individually selectable) is
    # the only no-listing case. See test_commander_entity_selection.py /
    # test_commander_object_selection.py for the selectable-listing coverage.
    from PyQt6.QtWidgets import QListWidget, QPlainTextEdit

    dialog, _yes, _skip = window._build_destructive_dialog("Delete", "Delete?")
    assert dialog.findChild(QListWidget, "selection_list") is None
    assert dialog.findChild(QPlainTextEdit, "entity_listing") is None


def test_bypass_skips_enumeration(window, captured, monkeypatch):
    def _fail(command, extra_args=None):
        raise AssertionError("enumeration must not run when confirmations are skipped")

    monkeypatch.setattr(window, "_capture_dry_run_summaries", _fail)
    window._skip_confirmations = {"terminate"}
    window._terminate_all_compute_requirements_action()
    assert captured == [("yd computerequirement terminate", ["-y"])]


def test_delete_runs_when_confirmed(window, captured, monkeypatch):
    monkeypatch.setattr(
        window,
        "_capture_dry_run_objects",
        lambda command, extra_args: [
            ObjectSummary(path="S3:b/pfx/obj", name="obj", is_dir=False)
        ],
    )
    monkeypatch.setattr(
        window,
        "_confirm_destructive",
        lambda *a, **k: Confirmation(proceed=True, handles=["S3:b/pfx/obj"]),
    )
    window._discovery.tag = "my-tag"
    window._delete_objects_action()
    assert captured == [("yd data delete", ["-Ry", "S3:b/pfx/obj"])]


def test_delete_declined_does_not_run(window, captured, monkeypatch):
    monkeypatch.setattr(
        window,
        "_capture_dry_run_objects",
        lambda command, extra_args: [
            ObjectSummary(path="S3:b/pfx/obj", name="obj", is_dir=False)
        ],
    )
    monkeypatch.setattr(
        window,
        "_confirm_destructive",
        lambda *a, **k: Confirmation(proceed=False, handles=None),
    )
    window._delete_objects_action()
    assert captured == []


def test_delete_none_match_logs_and_skips(window, captured, monkeypatch):
    monkeypatch.setattr(
        window, "_capture_dry_run_objects", lambda command, extra_args: []
    )
    window._discovery.tag = "my-tag"
    window.log_output.setPlainText("")
    window._delete_objects_action()
    assert captured == []
    assert "No objects match 'my-tag*'" in window.log_output.toPlainText()


def test_delete_refuses_when_there_is_no_tag_and_no_path(window, captured):
    # With no configuration file selected nothing is discovered, so there is no
    # tag to build the default '<tag>*' path from — and with confirmations
    # suppressed 'yd data delete -Ry None*' is what acting on a guess would mean.
    window._config_file = None
    window._discovery.tag = None
    window.log_output.setPlainText("")

    window._delete_objects_action()

    assert captured == []
    assert NO_OBJECT_PATH in window.log_output.toPlainText()


def test_download_refuses_when_there_is_no_tag_and_no_path(window, captured):
    window._config_file = None
    window._discovery.tag = None
    window.log_output.setPlainText("")

    window._download_results_action()

    assert captured == []
    assert NO_OBJECT_PATH in window.log_output.toPlainText()


def test_delete_enumeration_failure_falls_back(window, captured, monkeypatch):
    monkeypatch.setattr(
        window, "_capture_dry_run_objects", lambda command, extra_args: None
    )
    calls = []
    monkeypatch.setattr(
        window,
        "_confirm_destructive",
        lambda action_key, title, body, names=None, rows=None: (
            calls.append(rows) or Confirmation(proceed=True, handles=None)
        ),
    )
    window._discovery.tag = "my-tag"
    window._delete_objects_action()
    assert captured == [("yd data delete", ["-Ry", "my-tag*"])]
    assert calls[0] is None


def test_delete_dry_run_skips_confirmation(window, captured, monkeypatch):
    # Dry run is a harmless preview: it must run even when confirmation is denied.
    monkeypatch.setattr(
        window,
        "_confirm_destructive",
        lambda *a, **k: Confirmation(proceed=False, handles=None),
    )
    listed: list = []
    monkeypatch.setattr(
        window,
        "_capture_dry_run_objects",
        lambda command, extra_args: (
            listed.append((command, extra_args))
            or [ObjectSummary(path="my-tag/a", name="a", is_dir=False)]
        ),
    )
    window._discovery.tag = "my-tag"
    window.dry_run_objects.setChecked(True)
    window._delete_objects_action()
    assert listed == [("yd data delete", ["-R", "my-tag*"])], "listed for first"
    assert captured == [("yd data delete", ["-Ry", "my-tag*", "-D"])]


def test_a_delete_dry_run_matching_nothing_says_so(window, captured, monkeypatch):
    monkeypatch.setattr(
        window, "_capture_dry_run_objects", lambda command, extra_args: []
    )
    window._discovery.tag = "my-tag"
    window.dry_run_objects.setChecked(True)
    window._delete_objects_action()
    assert captured == []
    assert "No objects match 'my-tag*'" in window.log_output.toPlainText()


def test_delete_bypass_logs_the_suppression(window, captured, monkeypatch):
    # Recursive object deletion is arguably where the "never silent" bypass
    # log matters most, so it must log the suppression the same way the
    # entity-based destructive actions do.
    window._skip_confirmations = {"delete"}
    window._discovery.tag = "my-tag"
    window.log_output.setPlainText("")
    window._delete_objects_action()
    assert captured == [("yd data delete", ["-Ry", "my-tag*"])]
    assert (
        "Confirmations suppressed for 'delete'; deleting all objects matching"
        " 'my-tag*'" in window.log_output.toPlainText()
    )


def test_skip_confirmations_key_short_circuits(window, captured):
    # With this action's key in the bypass set, no dialog is created (exec would
    # block offscreen) and the command runs directly.
    window._skip_confirmations = {"terminate"}
    window._terminate_all_compute_requirements_action()
    assert captured == [("yd computerequirement terminate", ["-y"])]


def test_yes_flag_disables_all_confirmations(qapp):
    # Launching with disable_confirmations=True (the -y/--yes flag) makes every
    # destructive action auto-confirm with no dialog, across all action keys.
    win = YellowDogApp(StartupSettings(disable_confirmations=True))
    assert win._confirm_destructive("terminate", "t", "b") == Confirmation(
        proceed=True, handles=None
    )
    assert win._confirm_destructive("delete", "t", "b") == Confirmation(
        proceed=True, handles=None
    )


def test_confirmations_enabled_by_default(window):
    # Default construction leaves confirmations enabled.
    assert window._confirmations_disabled is False


def test_skip_confirmations_is_per_action(window):
    # The bypass is per-action: a key present short-circuits its own action, but
    # a different action's key is unaffected. Assert directly on the helper's
    # short-circuit (no dialog is created when the key is present).
    window._skip_confirmations = {"terminate"}
    assert window._confirm_destructive("terminate", "t", "b") == Confirmation(
        proceed=True, handles=None
    )
    assert "shutdown" not in window._skip_confirmations


def test_scope_phrase_tags_and_names(window):
    window._discovery.namespace, window._discovery.tag = "ns", "tg"
    assert window._scope_phrase("tags") == " in namespace 'ns' with tags including 'tg'"
    assert (
        window._scope_phrase("names") == " in namespace 'ns' with names including 'tg'"
    )


def test_scope_phrase_generic_when_unknown(window):
    window._discovery.namespace = None
    window._discovery.tag = None
    assert window._scope_phrase("tags") == " in the current namespace and tag"


# --- Download / Delete -------------------------------------------------------


def test_download(window, captured, monkeypatch):
    # Destination and path assembly, exercised through the enumeration-failure
    # fallback (which downloads the whole pattern).
    # The chooser path is covered in tests/test_commander_download_selection.py.
    monkeypatch.setattr(
        window, "_capture_dry_run_objects", lambda command, extra_args: None
    )
    window._config_file = "cfg/config.toml"
    window._discovery.tag = "my-tag"
    window._download_results_action()
    expected_dst = join(dirname(abspath("cfg/config.toml")), RESULTS_DIR)
    assert captured == [("yd data download", ["--into", expected_dst, "my-tag*"])]


def test_delete_with_path_override_and_dry_run(window, captured):
    window.object_path_override.setPlainText("prefix/*")
    window.dry_run_objects.setChecked(True)
    window._delete_objects_action()
    assert captured == [("yd data delete", ["-Ry", "prefix/*", "-D"])]


# --- Results / view actions work without a config file -----------------------


def test_download_results_no_config_uses_cwd(window, captured, monkeypatch):
    monkeypatch.setattr(
        window, "_capture_dry_run_objects", lambda command, extra_args: None
    )
    window._config_file = None
    window._discovery.tag = "my-tag"
    expected_path = window._object_path()
    window._download_results_action()
    assert captured == [
        (
            "yd data download",
            ["--into", os.path.join(os.getcwd(), RESULTS_DIR), expected_path],
        )
    ]


# --- Namespace / tag / user-variable assembly --------------------------------


def test_namespace_tag_and_user_vars_assembly(window):
    window.user_variables.setPlainText("x=y a=b")
    window.namespace_override.setPlainText("my-ns")
    window.tag_override.setPlainText("my-tag")
    assert window._namespace_tag_and_user_vars() == [
        "-n",
        "my-ns",
        "-t",
        "my-tag",
        "-v",
        "x=y",
        "-v",
        "a=b",
    ]


def test_properties_follow_the_variables_joined_to_their_flag(window):
    # Joined, so that a value beginning with '-' is never read as an option
    window.user_variables.setPlainText("x=y")
    window.properties.setPlainText(
        """workRequirement.workerTags='["a", "b"]' common.tag=-odd"""
    )
    assert window._namespace_tag_and_user_vars() == [
        "-v",
        "x=y",
        '--property=workRequirement.workerTags=["a", "b"]',
        "--property=common.tag=-odd",
    ]


def test_properties_reach_every_yd_command(window, captured):
    window.follow_worker_pool.setChecked(False)
    window._config_file = None
    window.properties.setPlainText("workerPool.name=wp")
    window._create_worker_pool_action()
    command, args = captured[0]
    assert command == "yd workerpool provision"
    assert window._build_command_args(command, args, yd_command=True) == [
        "--nc",
        "--nf",
        "--pp",
        "--property=workerPool.name=wp",
    ]


@pytest.mark.parametrize(
    "action",
    [
        "_submit_work_requirement_action",
        "_add_to_work_requirement_action",
        "_create_worker_pool_action",
        "_resize_worker_pool_action",
        "_cancel_work_requirements_action",
        "_shutdown_all_worker_pools_action",
        "_terminate_all_compute_requirements_action",
        "_download_results_action",
        "_delete_objects_action",
    ],
)
def test_unbalanced_properties_refuse_every_action(
    window, captured, monkeypatch, action
):
    # Refused before any listing, which would otherwise fail and be reported
    # as the listing failing rather than as the quoting mistake it is
    listings: list[str] = []
    monkeypatch.setattr(
        window,
        "_capture_json",
        lambda command, *args, **kwargs: listings.append(command),
    )
    window._discovery.tag = "my-tag"
    window.log_output.setPlainText("")
    window.properties.setPlainText("common.tag='unclosed")

    getattr(window, action)()

    assert captured == []
    assert listings == []
    assert "Cannot use the Properties field" in window.log_output.toPlainText()


def test_unbalanced_properties_refuse_a_typed_yd_command(window, captured):
    window.properties.setPlainText("common.tag='unclosed")
    window._run_any_command_core("yd list -w")
    assert captured == []
    assert "Cannot use the Properties field" in window.log_output.toPlainText()


def test_a_typed_yd_command_is_split_with_quoting(window, captured):
    window._run_any_command_core(
        "yd workrequirement submit --property 'workRequirement.name=a b'"
    )
    assert captured == [
        ("yd workrequirement submit", ["--property", "workRequirement.name=a b"])
    ]


def test_a_typed_noun_and_verb_are_one_command(window, captured):
    # So that what Commander adds comes after the verb, where the noun's
    # dispatcher expects it
    window._run_any_command_core("yd wr submit -r wr.json")
    assert captured == [("yd wr submit", ["-r", "wr.json"])]
    args = window._build_command_args("yd wr submit", ["-r", "wr.json"], False)
    assert args[-4:] == ["-r", "wr.json", "--nf", "--pp"]


def test_a_noun_with_no_verb_is_run_as_typed(window, captured):
    # The noun's own help, or its usage error, is the CLI's to give
    window._run_any_command_core("yd wr --help")
    assert captured == [("yd wr", ["--help"])]


def test_a_command_is_one_word_with_yd(window, captured):
    window._run_any_command_core("yd list work-requirements")
    assert captured == [("yd list", ["work-requirements"])]
    args = window._build_command_args("yd list", ["work-requirements"], False)
    assert args[-3:] == ["work-requirements", "--nf", "--pp"]


def test_a_noun_with_no_verb_is_given_nothing(window):
    # Its help, or its usage error, is the dispatcher's: '--nc' added after
    # 'yd wr' would be refused as an option before the verb
    assert window._build_command_args("yd wr", ["--help"], False) == ["--help"]


@pytest.mark.parametrize("command", ["yd submit", "yd frob", "yd commander"])
def test_a_yd_command_the_registry_lacks_is_given_nothing(window, command):
    # The dispatcher refuses 'yd submit' and 'yd frob' as typed; yd commander
    # takes none of the options
    window._config_file = None
    window.namespace_override.setPlainText("ns")
    assert window._build_command_args(command, ["x"], False) == ["x"]


def test_an_old_yd_script_name_still_runs(window, captured):
    window._run_any_command_core("yd-list work-requirements")
    assert captured == [("yd-list", ["work-requirements"])]


def test_an_unknown_yd_word_runs_the_cli_not_the_shell(window, captured):
    # Handed to the shell, another 'yd' on the PATH would run; the CLI's
    # dispatcher reports the word instead
    window._run_any_command_core("yd frob x")
    assert captured == [("yd frob", ["x"])]
    assert cli_program("yd frob", ["x"]) == (
        sys.executable,
        ["-m", "yellowdog_cli.yd", "frob", "x"],
    )


def test_an_unbalanced_typed_yd_command_is_refused(window, captured):
    window._run_any_command_core(
        "yd workrequirement submit --property 'workRequirement.name=a"
    )
    assert captured == []
    assert "Cannot use the command field" in window.log_output.toPlainText()


def test_namespace_tag_and_user_vars_empty(window):
    assert window._namespace_tag_and_user_vars() == []


# --- Object path -------------------------------------------------------------


def test_object_path_defaults_to_tag_glob(window):
    window._discovery.tag = "my-tag"
    assert window._object_path() == "my-tag*"


def test_object_path_uses_override(window):
    window._discovery.tag = "my-tag"
    window.object_path_override.setPlainText("custom/path/*")
    assert window._object_path() == "custom/path/*"


def test_object_path_is_unknown_without_a_tag_or_override(window):
    # Interpolating the missing tag would produce the literal 'None*' and hand
    # that to yd data download / yd data delete as the scope to act on.
    window._discovery.tag = None
    assert window._object_path() is None


def test_object_path_uses_the_override_even_without_a_tag(window):
    window._discovery.tag = None
    window.object_path_override.setPlainText("custom/path/*")
    assert window._object_path() == "custom/path/*"


def test_download_refuses_when_no_object_path_can_be_worked_out(window, captured):
    window._discovery.tag = None

    window._download_results_action()

    assert captured == []
    assert "no object path" in window.log_output.toPlainText().lower()


def test_delete_refuses_when_no_object_path_can_be_worked_out(window, captured):
    window._discovery.tag = None

    window._delete_objects_action()

    assert captured == []
    assert "no object path" in window.log_output.toPlainText().lower()


def test_delete_refuses_even_with_confirmations_suppressed(window, captured):
    # The dangerous combination: '--yes' skips the confirmation, so 'None*' would
    # go straight to 'yd data delete -Ry', deleting anything named 'None...'.
    window._discovery.tag = None
    window._confirmations_disabled = True

    window._delete_objects_action()

    assert captured == []


def test_dry_run_refuses_too_when_no_object_path_can_be_worked_out(window, captured):
    # A dry run reporting on 'None*' says 'nothing matches', which reads as
    # reassurance about the wrong question.
    window._discovery.tag = None
    window.dry_run_objects.setChecked(True)

    window._download_results_action()
    window._delete_objects_action()

    assert captured == []


# --- Config-file requirement -------------------------------------------------


def test_check_config_file_false_without_config(window):
    # No config selected -> operations are blocked (the documented "config
    # required" behaviour).
    assert window._config_file is None
    assert window._check_config_file(quiet=True) is False


# --- Follow / dry-run mutual exclusion ---------------------------------------


def test_follow_and_dry_run_are_mutually_exclusive_work(window):
    # Checking dry-run turns follow off; checking follow turns dry-run off.
    window.dry_run.setChecked(True)
    assert window.follow_progress.isChecked() is False
    window.follow_progress.setChecked(True)
    assert window.dry_run.isChecked() is False


def test_follow_and_dry_run_are_mutually_exclusive_worker_pool(window):
    window.dry_run_worker_pool.setChecked(True)
    assert window.follow_worker_pool.isChecked() is False
    window.follow_worker_pool.setChecked(True)
    assert window.dry_run_worker_pool.isChecked() is False


# --- Command-arg construction (config source injection) ----------------------


def test_build_args_yd_command_no_config(window):
    window._config_file = None
    args = window._build_command_args(
        "yd workrequirement submit", ["-r", "wr.json"], yd_command=True
    )
    assert args == ["--nc", "--nf", "--pp", "-r", "wr.json"]


def test_build_args_yd_command_with_config(window):
    window._config_file = "d/config.toml"
    args = window._build_command_args(
        "yd workrequirement submit", ["-r", "wr.json"], yd_command=True
    )
    assert args == ["-c", "config.toml", "--nf", "--pp", "-r", "wr.json"]


def test_build_args_any_yd_command_no_config(window):
    window._config_file = None
    args = window._build_command_args("yd-list", ["-w"], yd_command=False)
    assert args == ["--nc", "-w", "--nf", "--pp"]


def test_build_args_any_yd_command_with_config(window):
    window._config_file = "d/config.toml"
    args = window._build_command_args("yd-list", ["-w"], yd_command=False)
    assert args == ["-c", "config.toml", "-w", "--nf", "--pp"]


def test_build_args_any_yd_command_respects_user_config_flag(window):
    window._config_file = None
    # User already supplied a config flag: do not inject another.
    args = window._build_command_args("yd-list", ["--nc", "-w"], yd_command=False)
    assert args == ["--nc", "-w", "--nf", "--pp"]


def test_a_typed_standalone_yd_command_is_given_only_nf(window, captured):
    # yd-version takes none of the configuration options added to the others,
    # but is not handed to the shell for that reason, which would fail where
    # the shell does; it does take '--nf', and the output window has no colour
    window._config_file = "d/config.toml"
    window.namespace_override.setPlainText("ns")
    window.properties.setPlainText("common.tag='unclosed")  # not its concern
    window._run_any_command_core("yd-version --json")
    assert captured == [("yd-version", ["--json"])]
    assert window._build_command_args("yd-version", ["--json"], yd_command=False) == [
        "--json",
        "--nf",
    ]


@pytest.mark.parametrize("typed", ["--nf", "--no-format"])
def test_a_typed_nf_is_not_given_twice(window, typed):
    assert window._build_command_args("yd-help", [typed], yd_command=False) == [typed]


@pytest.mark.parametrize("command", sorted(UNDECORATED_YD_COMMANDS))
def test_the_standalone_commands_given_nf_are_those_taking_it(command):
    # The list is derived from the registry; held here to what each one's
    # '--help' actually offers
    program, args = cli_program(command, ["--help"])
    result = subprocess.run(
        [program, *args], capture_output=True, text=True, timeout=60, check=False
    )
    assert result.returncode == 0, result.stderr
    takes_nf = "--nf" in result.stdout
    assert takes_nf == (command in NO_FORMAT_UNDECORATED_YD_COMMANDS)


@pytest.mark.parametrize("command", ["yd help", "yd version", "yd schema"])
def test_a_standalone_command_in_the_yd_form_is_given_nf_alone(window, command):
    assert window._build_command_args(command, [], yd_command=False) == ["--nf"]


def test_a_standalone_command_in_the_yd_form_without_nf_is_given_nothing(window):
    assert window._build_command_args(
        "yd jsonnet fromjson", ["a.json"], yd_command=False
    ) == ["a.json"]


def test_a_standalone_command_without_nf_is_given_nothing(window):
    assert window._build_command_args(
        "yd-jsonnet-fromjson", ["a.json"], yd_command=False
    ) == ["a.json"]


def test_a_typed_non_yd_command_goes_to_the_shell_by_its_full_path(
    window, captured, monkeypatch
):
    from yellowdog_cli.commander import commander

    monkeypatch.setattr(
        commander, "shell_command", lambda: (r"C:\Windows\System32\cmd.exe", "/c")
    )
    window._run_any_command_core("dir *.toml")
    assert captured == [(r"C:\Windows\System32\cmd.exe", ["/c", "dir *.toml"])]


def test_build_args_shell_command_unchanged(window):
    window._config_file = None
    args = window._build_command_args("sh", ["-c", "ls"], yd_command=False)
    assert args == ["-c", "ls"]


class TestConfigDataFile:
    """
    Show WR/WP with no definition file selected reads the configuration's
    workRequirementData/workerPoolData, resolving a {{variable}} in it with
    yd-variables, run as every child is: under Commander's own interpreter
    (cli_program()), with CHILD_ENVIRONMENT, '-q' so a warning cannot spoil
    the JSON, and a failure falling back to the variable's default.
    """

    @pytest.fixture(autouse=True)
    def _started(self, window, qapp):
        # The window's deferred start-up (_set_config_file, by singleShot(0))
        # would otherwise run in the child's nested event loop and deselect
        # the configuration file a test selected
        qapp.processEvents()

    @staticmethod
    def _config(tmp_path) -> str:
        config = tmp_path / "config.toml"
        config.write_text(
            '[workRequirement]\nworkRequirementData = "{{wr_file:=default.json}}"\n',
            encoding="utf-8",
        )
        return str(config)

    @staticmethod
    def _children(monkeypatch, script: str) -> list[tuple[str, list[str]]]:
        """
        Run 'script' as Python in place of each child, recording what each
        would have been.
        """
        started: list[tuple[str, list[str]]] = []

        def program(command, args):
            started.append((command, args))
            return sys.executable, ["-c", script]

        monkeypatch.setattr(command_running_module, "cli_program", program)
        return started

    def test_a_variable_is_resolved_by_yd_variables(
        self, window, monkeypatch, tmp_path
    ):
        window._config_file = self._config(tmp_path)
        started = self._children(
            monkeypatch, "import json; print(json.dumps({'wr_file': 'real.json'}))"
        )
        path = window._get_config_data_file("workRequirementData")
        assert path == join(str(tmp_path), "real.json")
        [(command, args)] = started
        assert command == "yd variables"
        assert args[:2] == ["-c", "config.toml"]
        assert "-q" in args and "wr_file" in args

    def test_a_failure_falls_back_to_the_default(self, window, monkeypatch, tmp_path):
        window._config_file = self._config(tmp_path)
        self._children(monkeypatch, "import sys; sys.exit(3)")
        path = window._get_config_data_file("workRequirementData")
        assert path == join(str(tmp_path), "default.json")

    def test_the_child_is_given_commanders_environment(
        self, window, monkeypatch, tmp_path
    ):
        # Not subprocess.run() with the inherited environment, which would
        # decode strictly in the locale's encoding
        window._config_file = self._config(tmp_path)
        self._children(
            monkeypatch,
            "import json, os;"
            " print(json.dumps({'wr_file': os.environ.get('PYTHONIOENCODING', 'unset')}))",
        )
        path = window._get_config_data_file("workRequirementData")
        assert path == join(str(tmp_path), "utf-8")


@pytest.mark.parametrize(
    "command",
    sorted(name for name in COMMANDS if name not in UNDECORATED_YD_COMMANDS),
)
def test_a_typed_command_is_given_only_the_overrides_it_takes(window, command):
    # Added to every typed command, the Namespace, Tag, Variables and
    # Properties fields would make 'yd-show <id>' fail with
    # "unrecognized arguments: -n", and 'yd cloudinfo instance-types' read
    # the namespace as its type
    window._config_file = None
    window.namespace_override.setPlainText("ns")
    window.tag_override.setPlainText("tg")
    window.user_variables.setPlainText("a=1")
    window.properties.setPlainText("common.x=1")
    args = window._build_command_args(command, [], yd_command=False)
    registered = COMMANDS[command]
    for flag, option in (("-n", NAMESPACE), ("-t", TAG), ("-v", VARIABLE)):
        assert (flag in args) == registered.has(option), (command, flag)
    assert any(a.startswith("--property=") for a in args) == registered.has(PROPERTY)


def test_a_noun_verb_is_not_given_an_option_it_hides(window):
    # yd instance terminate takes Instance IDs alone, and refuses -n
    window.namespace_override.setPlainText("ns")
    assert window._namespace_tag_and_user_vars("yd instance terminate") == []
    assert window._namespace_tag_and_user_vars("yd cr terminate")[:2] == ["-n", "ns"]


# --- Small things the review found --------------------------------------------


def test_a_typed_end_of_options_keeps_the_added_flags_options(window):
    # A command typed in the command box: after '--' they would be objects
    # to delete, named '--nf' and '--pp'
    args = window._build_command_args(
        "yd data delete", ["-R", "--", "-odd.txt"], yd_command=False
    )
    end = args.index("--")
    assert {"--nf", "--pp"} <= set(args[:end])
    assert args[end + 1 :] == ["-odd.txt"]


def test_a_commented_out_definition_file_is_not_taken(window, tmp_path):
    config = tmp_path / "config.toml"
    config.write_text(
        '[workRequirement]\n# workRequirementData = "old.json"\n'
        'workRequirementData = "current.json"\n',
        encoding="utf-8",
    )
    window._config_file = str(config)
    found = window._get_config_data_file("workRequirementData")
    assert found is not None and found.endswith("current.json")


def test_copy_and_save_keep_their_tooltips_unfiltered(window):
    tooltips = [
        window.copy_command_output.toolTip(),
        window.save_command_output.toolTip(),
    ]
    window._output.log("a line")
    assert tooltips[0] and tooltips[1]
    assert [
        window.copy_command_output.toolTip(),
        window.save_command_output.toolTip(),
    ] == tooltips


def test_the_quit_dialog_names_a_yd_command_as_typed(window, monkeypatch):
    # Its program is the Python interpreter that runs it
    monkeypatch.setattr(
        command_running_module, "cli_program", lambda command, args: ("sleep", ["30"])
    )
    window._run_command_in_subprocess("yd version", [])
    process = window._processes[-1]
    process.waitForStarted(2000)
    named: list[str] = []

    class Shown(Exception):
        pass

    def dialog(names):
        named.extend(names)
        raise Shown

    monkeypatch.setattr(window, "_build_quit_dialog", dialog)
    try:
        with pytest.raises(Shown):
            window._confirm_quit([process])
        assert named[0].startswith("yd version")
    finally:
        window.shutdown()


def test_the_newest_offered_row_is_preselected():
    from yellowdog_cli.commander.selection import newest_entity_id

    parsed = [
        {"id": "older", "createdTime": "2026-10-01T00:00:00Z"},
        {"id": "newer-finishing", "createdTime": "2026-10-09T00:00:00Z"},
    ]
    assert newest_entity_id(parsed) == "newer-finishing"
    assert newest_entity_id(parsed, {"older"}) == "older"


def test_abort_tasks_starts_unticked(window):
    assert window.abort_tasks.isChecked() is False


def test_cancel_with_abort_tasks_ticked_cancels_and_aborts(
    window, captured, monkeypatch
):
    entity = EntitySummary(id="ydid:x:1", name="x", status="RUNNING")
    listed: list = []
    titles: list[str] = []
    monkeypatch.setattr(
        window,
        "_capture_dry_run_summaries",
        lambda command, extra_args=None: listed.append(extra_args) or [entity],
    )
    monkeypatch.setattr(
        window,
        "_confirm_destructive",
        lambda key, title, *a, **k: (
            titles.append(title) or Confirmation(proceed=True, handles=[entity.id])
        ),
    )
    window.abort_tasks.setChecked(True)
    window.cancel_work_requirements.click()
    assert listed == [["--abort"]]
    assert titles == ["Cancel and Abort Work Requirements"]
    assert captured == [("yd workrequirement cancel", ["-ay", "ydid:x:1"])]


def test_a_plain_cancels_dont_ask_again_still_asks_before_aborting(
    window, captured, monkeypatch
):
    # 'Don't Ask Again' on Cancel alone must not let an abort through unasked
    monkeypatch.setattr(
        window, "_capture_dry_run_summaries", lambda command, extra_args=None: []
    )
    window._skip_confirmations = {"cancel"}
    window.abort_tasks.setChecked(True)
    window._cancel_work_requirements_action()
    assert captured == []
    assert "No matching Work Requirements" in window.log_output.toPlainText()
