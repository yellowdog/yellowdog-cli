"""
The action commands' '--json' result: an array of
{"id", "name", "type", "action", "outcome"}, one per entity acted on (or
skipped, or failed), printed once by the wrapper.

Each test drives the command's real main() through main_wrapper, with the
client mocked, and parses stdout: a well-formed document on stdout alone is
the contract, so nothing here asserts what was handed to a printer.
"""

import warnings
from json import loads as json_loads
from types import SimpleNamespace
from typing import Any
from unittest.mock import ANY, MagicMock

import pytest
import qt_guard
from requests import ConnectionError as ConnectionError_
from requests import HTTPError, Response
from yellowdog_client.model import (
    ComputeRequirementStatus,
    ComputeRequirementSummary,
    ConfiguredWorkerPool,
    InstanceStatus,
    ProvisionedWorkerPool,
    TaskStatus,
    WorkerPoolStatus,
    WorkerPoolSummary,
    WorkRequirementStatus,
    WorkRequirementSummary,
)

import yellowdog_cli.abort as yd_abort
import yellowdog_cli.boost as yd_boost
import yellowdog_cli.cancel as yd_cancel
import yellowdog_cli.compute_deprovision as yd_compute_deprovision
import yellowdog_cli.compute_reprovision as yd_compute_reprovision
import yellowdog_cli.compute_restart as yd_compute_restart
import yellowdog_cli.compute_stop as yd_compute_stop
import yellowdog_cli.finish as yd_finish
import yellowdog_cli.hold as yd_hold
import yellowdog_cli.resize as yd_resize
import yellowdog_cli.shutdown as yd_shutdown
import yellowdog_cli.start as yd_start
import yellowdog_cli.terminate as yd_terminate
import yellowdog_cli.utils.action_runner as action_runner_module
import yellowdog_cli.utils.compute_action_common as cac_module
import yellowdog_cli.utils.entity_utils as entity_utils_module
import yellowdog_cli.utils.event_printing as event_printing_module
import yellowdog_cli.utils.interactive as interactive_module
import yellowdog_cli.utils.printing as printing_module
import yellowdog_cli.utils.results as results_module
import yellowdog_cli.utils.start_hold_common as shc_module
import yellowdog_cli.utils.work_targets as work_targets
import yellowdog_cli.utils.wrapper as wrapper_module
from yellowdog_cli.utils import output_settings
from yellowdog_cli.utils.entity_names import RN_REQUIREMENT_TEMPLATE, RN_SOURCE_TEMPLATE
from yellowdog_cli.utils.entity_utils import (
    get_worker_pool_by_id,
    get_worker_pool_id_by_name,
)
from yellowdog_cli.utils.exit_codes import ExitCode
from yellowdog_cli.utils.lazy import value as lazy_value
from yellowdog_cli.utils.results import record_action, reset_results

WR_ID_1 = "ydid:workreq:000000:11111111-1111-1111-1111-111111111111"
WR_ID_2 = "ydid:workreq:000000:22222222-2222-2222-2222-222222222222"
WP_ID = "ydid:wrkrpool:000000:33333333-3333-3333-3333-333333333333"
NODE_ID = "ydid:node:000000:44444444-4444-4444-4444-444444444444"
CR_ID = "ydid:compreq:000000:55555555-5555-5555-5555-555555555555"
CR_ID_2 = CR_ID.replace("5555-5555-5555", "5555-5555-7777")
TASK_ID = "ydid:task:000000:66666666-6666-6666-6666-666666666666"
ALLOWANCE_ID = "ydid:allow:000000:77777777-7777-7777-7777-777777777777"
ALLOWANCE_ID_2 = "ydid:allow:000000:88888888-8888-8888-8888-888888888888"
ALLOWANCE_ID_3 = "ydid:allow:000000:99999999-9999-9999-9999-999999999999"
INSTANCE_ID = "i-0123456789abcdef0"

_DEFAULTS = {
    "json_output": True,
    "dry_run": False,
    "quiet": False,
    "interactive": False,
    "auto_select_all": False,
    "follow": False,
    "wait": False,
    "timeout": None,
    "abort": False,
    "terminate": False,
    "yes": True,
    "no_format": True,
    "count_only": False,
    "print_pid": False,
    "output_file": None,
    "strip_ids": False,
    "debug": False,
    "details": False,
    "reverse": None,
    "sort": None,
    "validate": False,
    "jsonnet_dry_run": False,
    # yd-create's and yd-remove's resource given on the command line
    "resource_type": None,
    "resource_properties": [],
}


@pytest.fixture()
def run(monkeypatch, capsys):
    """
    Return run(module, main_module=None, confirm=True, also=(), **args):
    patch every module's ARGS_PARSER (and that of each module in 'also'),
    CLIENT and CONFIG_COMMON (the wrapper's, which a command taking a
    RunContext is given), run main_module.main()
    (default: module) through the wrapper, and return (parsed stdout,
    stderr, client). The exit code is left in run.exit_code.
    """
    reset_results()

    def _run(module, main_module=None, confirm=True, client=None, also=(), **values):
        args = MagicMock(**{**_DEFAULTS, **values})
        client = client or MagicMock()
        config = MagicMock(
            namespace="ns", name_tag="tag", url="https://u", use_pac=False
        )
        for target in (
            module,
            results_module,
            printing_module,
            interactive_module,
            wrapper_module,
            *also,
        ):
            # A library module (utils/resource_creation.py) reads no ARGS_PARSER
            if hasattr(target, "ARGS_PARSER"):
                monkeypatch.setattr(target, "ARGS_PARSER", args)
        output_settings.configure_output(args)
        # A command taking a RunContext gets these from the wrapper's own;
        # one importing them by name has its own patched as well
        if hasattr(module, "CLIENT"):
            monkeypatch.setattr(module, "CLIENT", client)
            monkeypatch.setattr(wrapper_module, "CLIENT", MagicMock())
        else:
            monkeypatch.setattr(wrapper_module, "CLIENT", client)
        monkeypatch.setattr(wrapper_module, "CONFIG_COMMON", config)
        if hasattr(module, "CONFIG_COMMON"):
            monkeypatch.setattr(module, "CONFIG_COMMON", config)
        for target in (module, action_runner_module):
            if hasattr(target, "confirmed"):
                monkeypatch.setattr(target, "confirmed", lambda msg: confirm)
        with pytest.raises(SystemExit) as exit_info:
            (main_module or module).main()
        _run.exit_code = exit_info.value.code  # type: ignore[attr-defined]
        out, err = capsys.readouterr()
        return json_loads(out), err, client

    yield _run
    reset_results()


def _response(status_code: int) -> Response:
    response = Response()
    response.status_code = status_code
    return response


def _wr(id_: str, name: str, status=WorkRequirementStatus.RUNNING):
    return WorkRequirementSummary(id=id_, name=name, namespace="ns", status=status)


def _action(id_, name, type_, action, outcome, **extra) -> dict:
    return {
        "id": id_,
        "name": name,
        "type": type_,
        "action": action,
        "outcome": outcome,
        **extra,
    }


# ---------------------------------------------------------------------------
# record_action() itself
# ---------------------------------------------------------------------------


class TestRecordAction:
    def test_an_entity_with_an_error(self, monkeypatch, capsys):
        args = MagicMock(**_DEFAULTS)
        output_settings.configure_output(args)
        output_settings.configure_output(args)
        reset_results()
        record_action(
            SimpleNamespace(id="i", name="n"), "tasks", "abort", "failed", "boom"
        )
        record_action(ALLOWANCE_ID, "allowances", "boost", "boosted", hours=3)
        record_action("a-name", "work-requirements", "cancel", "failed", "not found")
        results_module.flush_results()
        assert json_loads(capsys.readouterr().out) == [
            _action("i", "n", "tasks", "abort", "failed", error="boom"),
            _action(ALLOWANCE_ID, None, "allowances", "boost", "boosted", hours=3),
            _action(
                None,
                "a-name",
                "work-requirements",
                "cancel",
                "failed",
                error="not found",
            ),
        ]
        reset_results()


# ---------------------------------------------------------------------------
# yd-cancel
# ---------------------------------------------------------------------------


class TestCancel:
    def _fetch(self, monkeypatch, summaries):
        monkeypatch.setattr(
            yd_cancel,
            "get_filtered_work_requirement_summaries",
            lambda *a, **k: list(summaries),
        )

    def test_cancelled(self, run, monkeypatch):
        self._fetch(monkeypatch, [_wr(WR_ID_1, "wr-a"), _wr(WR_ID_2, "wr-b")])
        out, _, _ = run(yd_cancel, work_requirement_names=[])
        assert out == [
            _action(WR_ID_1, "wr-a", "work-requirements", "cancel", "cancelled"),
            _action(WR_ID_2, "wr-b", "work-requirements", "cancel", "cancelled"),
        ]

    def test_failed(self, run, monkeypatch):
        self._fetch(monkeypatch, [_wr(WR_ID_1, "wr-a")])
        client = MagicMock()
        client.work_client.cancel_work_requirement_by_id.side_effect = RuntimeError(
            "nope"
        )
        out, _, _ = run(yd_cancel, client=client, work_requirement_names=[])
        assert out == [
            _action(
                WR_ID_1, "wr-a", "work-requirements", "cancel", "failed", error="nope"
            )
        ]

    def test_declined_is_skipped(self, run, monkeypatch):
        self._fetch(monkeypatch, [_wr(WR_ID_1, "wr-a")])
        out, _, client = run(yd_cancel, confirm=False, work_requirement_names=[])
        assert out == [
            _action(WR_ID_1, "wr-a", "work-requirements", "cancel", "skipped")
        ]
        client.work_client.cancel_work_requirement_by_id.assert_not_called()

    def test_nothing_to_cancel_is_an_empty_array(self, run, monkeypatch):
        self._fetch(monkeypatch, [])
        out, _, _ = run(yd_cancel, work_requirement_names=[])
        assert out == []

    def test_dry_run_matches_the_real_path_with_would(self, run, monkeypatch):
        summaries = [_wr(WR_ID_1, "wr-a"), _wr(WR_ID_2, "wr-b")]
        self._fetch(monkeypatch, summaries)
        real, _, _ = run(yd_cancel, work_requirement_names=[])
        reset_results()
        dry, _, client = run(yd_cancel, dry_run=True, work_requirement_names=[])
        client.work_client.cancel_work_requirement_by_id.assert_not_called()
        assert [r["outcome"] for r in dry] == ["would cancel", "would cancel"]
        # The dry run adds the status Commander's confirmation shows
        assert [r.pop("status") for r in dry] == ["RUNNING", "RUNNING"]
        assert [{**r, "outcome": None} for r in dry] == [
            {**r, "outcome": None} for r in real
        ]

    def test_by_name(self, run, monkeypatch):
        monkeypatch.setattr(
            entity_utils_module,
            "get_filtered_work_requirement_summaries",
            lambda client, name=None, namespace=None, **k: (
                [_wr(WR_ID_1, "wr-a")] if name == "wr-a" else []
            ),
        )
        out, _, _ = run(yd_cancel, work_requirement_names=["wr-a", "missing"])
        assert out[0]["name"] == "missing" and out[0]["outcome"] == "failed"
        assert "Cannot find" in out[0]["error"]
        assert out[1] == _action(
            WR_ID_1, "wr-a", "work-requirements", "cancel", "cancelled"
        )

    def test_by_name_in_the_wrong_state_is_skipped(self, run, monkeypatch):
        monkeypatch.setattr(
            entity_utils_module,
            "get_filtered_work_requirement_summaries",
            lambda *a, **k: [_wr(WR_ID_1, "wr-a", WorkRequirementStatus.COMPLETED)],
        )
        out, err, _ = run(yd_cancel, abort=False, work_requirement_names=["wr-a"])
        assert out == [
            _action(
                WR_ID_1,
                "wr-a",
                "work-requirements",
                "cancel",
                "skipped",
                error="Work Requirement 'ns/wr-a' is already COMPLETED",
            )
        ]
        assert "is already COMPLETED" in err  # the warning, on stderr

    @pytest.mark.parametrize(
        "error, code",
        [
            (RuntimeError("401 Unauthorized"), ExitCode.AUTHENTICATION),
            (ConnectionError_("reset"), ExitCode.CONNECTION),
        ],
    )
    def test_a_session_failure_exits_with_its_code(self, run, monkeypatch, error, code):
        self._fetch(monkeypatch, [_wr(WR_ID_1, "wr-a"), _wr(WR_ID_2, "wr-b")])
        client = MagicMock()
        client.work_client.cancel_work_requirement_by_id.side_effect = error
        out, _, _ = run(yd_cancel, client=client, work_requirement_names=[])
        assert [r["outcome"] for r in out] == ["failed", "skipped"]
        assert run.exit_code == code

    def test_a_task(self, run):
        client = MagicMock()
        client.work_client.get_task_by_id.return_value = SimpleNamespace(
            id=TASK_ID, name="t1", status=TaskStatus.EXECUTING
        )
        out, _, _ = run(
            yd_cancel, client=client, abort=False, work_requirement_names=[TASK_ID]
        )
        assert out == [_action(TASK_ID, "t1", "tasks", "cancel", "cancelled")]


# ---------------------------------------------------------------------------
# yd-shutdown
# ---------------------------------------------------------------------------


def _wp(id_: str, name: str) -> WorkerPoolSummary:
    return WorkerPoolSummary(
        id=id_, name=name, namespace="ns", status=WorkerPoolStatus.RUNNING
    )


class TestShutdown:
    def test_shut_down(self, run, monkeypatch):
        monkeypatch.setattr(
            yd_shutdown,
            "get_worker_pool_summaries",
            lambda *a, **k: [_wp(WP_ID, "wp-tag")],
        )
        out, _, _ = run(yd_shutdown, worker_pool_nodes_list=[])
        assert out == [
            _action(WP_ID, "wp-tag", "worker-pools", "shutdown", "shut down")
        ]

    def test_dry_run(self, run, monkeypatch):
        monkeypatch.setattr(
            yd_shutdown,
            "get_worker_pool_summaries",
            lambda *a, **k: [_wp(WP_ID, "wp-tag")],
        )
        out, _, _ = run(yd_shutdown, dry_run=True, worker_pool_nodes_list=[])
        assert out == [
            _action(
                WP_ID,
                "wp-tag",
                "worker-pools",
                "shutdown",
                "would shutdown",
                status="RUNNING",
            )
        ]

    def test_by_id_with_a_node_and_the_compute_requirement(self, run):
        from yellowdog_client.model import NodeStatus

        get_worker_pool_by_id.cache_clear()
        pool = ProvisionedWorkerPool(
            id=WP_ID, name="wp-a", status=WorkerPoolStatus.RUNNING
        )
        pool.computeRequirementId = CR_ID
        client = MagicMock()
        client.worker_pool_client.get_worker_pool_by_id.return_value = pool
        client.worker_pool_client.get_node_by_id.return_value = SimpleNamespace(
            id=NODE_ID, status=NodeStatus.RUNNING
        )
        client.compute_client.terminate_compute_requirement_by_id.return_value = (
            SimpleNamespace(name="cr-a")
        )
        client.worker_pool_client.shutdown_node_by_id.side_effect = RuntimeError("gone")
        out, _, _ = run(
            yd_shutdown,
            client=client,
            terminate=True,
            worker_pool_nodes_list=[WP_ID, NODE_ID],
        )
        get_worker_pool_by_id.cache_clear()
        assert out == [
            _action(WP_ID, "wp-a", "worker-pools", "shutdown", "shut down"),
            _action(
                CR_ID,
                "cr-a",
                "compute-requirements",
                "terminate",
                "terminated",
                workerPoolId=WP_ID,
            ),
            _action(NODE_ID, None, "nodes", "shutdown", "failed", error="gone"),
        ]

    def test_a_failed_lookup_shuts_nothing_down(self, run):
        get_worker_pool_by_id.cache_clear()
        client = MagicMock()
        client.worker_pool_client.get_worker_pool_by_id.side_effect = RuntimeError(
            "lookup failed"
        )
        out, _, _ = run(
            yd_shutdown, client=client, terminate=True, worker_pool_nodes_list=[WP_ID]
        )
        get_worker_pool_by_id.cache_clear()
        assert out == [
            _action(
                WP_ID, None, "worker-pools", "shutdown", "failed", error="lookup failed"
            )
        ]
        client.worker_pool_client.shutdown_worker_pool_by_id.assert_not_called()
        assert run.exit_code == 1


# ---------------------------------------------------------------------------
# yd-terminate
# ---------------------------------------------------------------------------


def _cr(id_: str, name: str, status=ComputeRequirementStatus.RUNNING):
    return ComputeRequirementSummary(id=id_, name=name, status=status)


class TestTerminate:
    def test_terminated(self, run, monkeypatch):
        monkeypatch.setattr(
            cac_module,
            "get_compute_requirement_summaries",
            lambda *a, **k: [_cr(CR_ID, "cr-a")],
        )
        out, _, _ = run(
            cac_module, yd_terminate, compute_requirements_instances_or_nodes=[]
        )
        assert out == [
            _action(CR_ID, "cr-a", "compute-requirements", "terminate", "terminated")
        ]

    def test_dry_run(self, run, monkeypatch):
        monkeypatch.setattr(
            cac_module,
            "get_compute_requirement_summaries",
            lambda *a, **k: [_cr(CR_ID, "cr-a")],
        )
        out, _, _ = run(
            cac_module,
            yd_terminate,
            dry_run=True,
            compute_requirements_instances_or_nodes=[],
        )
        assert out == [
            _action(
                CR_ID,
                "cr-a",
                "compute-requirements",
                "terminate",
                "would terminate",
                status="RUNNING",
            )
        ]

    def test_an_instance(self, run, monkeypatch):
        instance = MagicMock(status=InstanceStatus.RUNNING)
        monkeypatch.setattr(cac_module, "get_instance_by_id", lambda *a, **k: instance)
        out, _, _ = run(
            cac_module,
            yd_terminate,
            compute_requirements_instances_or_nodes=[f"{CR_ID}.{INSTANCE_ID}"],
        )
        assert out == [
            _action(
                f"{CR_ID}.{INSTANCE_ID}",
                INSTANCE_ID,
                "instances",
                "terminate",
                "terminated",
            )
        ]


# ---------------------------------------------------------------------------
# yd-finish
# ---------------------------------------------------------------------------


class TestFinish:
    def test_finishing_ones_are_left_out(self, run, monkeypatch):
        listed = [
            _wr(WR_ID_1, "wr-a"),
            _wr(WR_ID_2, "wr-b", WorkRequirementStatus.FINISHING),
        ]
        monkeypatch.setattr(
            shc_module,
            "get_filtered_work_requirement_summaries",
            lambda *a, include_filter=None, **k: [
                wr for wr in listed if wr.status in (include_filter or [wr.status])
            ],
        )
        out, _, _ = run(shc_module, yd_finish, work_requirement_names=[])
        assert out == [
            _action(WR_ID_1, "wr-a", "work-requirements", "finish", "finished")
        ]

    def test_by_name_failed(self, run, monkeypatch):
        monkeypatch.setattr(
            entity_utils_module,
            "get_filtered_work_requirement_summaries",
            lambda *a, **k: [_wr(WR_ID_1, "wr-a")],
        )
        client = MagicMock()
        client.work_client.finish_work_requirement_by_id.side_effect = RuntimeError(
            "no"
        )
        out, _, _ = run(
            shc_module, yd_finish, client=client, work_requirement_names=["wr-a"]
        )
        assert out == [
            _action(
                WR_ID_1, "wr-a", "work-requirements", "finish", "failed", error="no"
            )
        ]


# ---------------------------------------------------------------------------
# yd-abort
# ---------------------------------------------------------------------------


TASK_ID_2 = TASK_ID.replace("6666-6666", "6666-7777")
TG_ID = "ydid:taskgrp:000000:11111111-1111-1111-1111-111111111111:1"


def _task(id_=TASK_ID, name="t1", status=TaskStatus.EXECUTING, tg="tg-id"):
    return SimpleNamespace(id=id_, name=name, status=status, taskGroupId=tg)


def _tg(id_="tg-id", name="tg-1"):
    return SimpleNamespace(id=id_, name=name)


class TestAbort:
    @pytest.fixture()
    def wrs(self, monkeypatch):
        """
        Work Requirements by (namespace, name): 'wr-a' (ID WR_ID_1) and
        'wr-b' (ID WR_ID_2) in 'ns', each with Task Group 'tg-1'.
        """
        known = {
            ("ns", "wr-a"): _wr(WR_ID_1, "wr-a"),
            ("ns", "wr-b"): _wr(WR_ID_2, "wr-b"),
        }
        lookups = []

        def lookup(client, name, namespace=None):
            lookups.append((namespace, name))
            return known.get((namespace, name))

        # Named targets are read by utils/work_targets.py
        monkeypatch.setattr(
            work_targets, "get_work_requirement_summary_by_name_or_id", lookup
        )
        for module in (yd_abort, work_targets):
            monkeypatch.setattr(
                module, "get_task_groups_from_wr_by_id", lambda client, wr_id: [_tg()]
            )
        return lookups

    def _client(self, tasks=(), by_id=None):
        client = MagicMock()
        client.work_client.get_tasks.return_value.list_all.return_value = list(tasks)
        if by_id is not None:
            client.work_client.get_task_by_id.side_effect = lambda i: by_id[i]
        return client

    def test_task_ids(self, run):
        client = self._client(
            by_id={TASK_ID: _task(), TASK_ID_2: _task(TASK_ID_2, "t2")}
        )
        client.work_client.cancel_task.side_effect = [None, RuntimeError("x")]
        out, _, _ = run(yd_abort, client=client, task_id_list=[TASK_ID, TASK_ID_2])
        assert out == [
            _action(TASK_ID, "t1", "tasks", "abort", "aborted"),
            _action(TASK_ID_2, "t2", "tasks", "abort", "failed", error="x"),
        ]

    def test_tasks_not_found_exit_6(self, run):
        client = self._client()
        client.work_client.get_task_by_id.side_effect = HTTPError(
            "404", response=_response(404)
        )
        out, _, _ = run(yd_abort, client=client, task_id_list=[TASK_ID, TASK_ID_2])
        assert [r["outcome"] for r in out] == ["failed", "failed"]
        assert run.exit_code == 6

    def test_a_named_target_naming_nothing_exits_6(self, run, wrs):
        out, _, _ = run(yd_abort, client=self._client(), task_id_list=["no-such"])
        assert [r["outcome"] for r in out] == ["failed"]
        assert run.exit_code == 6

    def test_a_refused_abort_exits_5(self, run):
        client = self._client(by_id={TASK_ID: _task()})
        client.work_client.cancel_task.side_effect = HTTPError(
            "403", response=_response(403)
        )
        _, err, _ = run(yd_abort, client=client, task_id_list=[TASK_ID])
        assert run.exit_code == 5
        # What to check, as the other action commands say it
        assert "required permissions" in err

    def test_failures_of_different_causes_exit_1(self, run):
        client = self._client(
            by_id={TASK_ID: _task(), TASK_ID_2: _task(TASK_ID_2, "t2")}
        )
        client.work_client.cancel_task.side_effect = [
            HTTPError("403", response=_response(403)),
            RuntimeError("x"),
        ]
        run(yd_abort, client=client, task_id_list=[TASK_ID, TASK_ID_2])
        assert run.exit_code == 1

    @pytest.mark.parametrize(
        "status", [TaskStatus.PENDING, TaskStatus.DOWNLOADING, TaskStatus.COMPLETED]
    )
    def test_a_task_named_by_id_is_aborted_whatever_its_state(self, run, status):
        task = _task(status=status)
        client = self._client(by_id={TASK_ID: task})
        out, _, _ = run(yd_abort, client=client, task_id_list=[TASK_ID])
        assert out == [_action(TASK_ID, "t1", "tasks", "abort", "aborted")]
        client.work_client.cancel_task.assert_called_once_with(task, abort=True)

    def test_a_work_requirement_aborts_its_running_tasks(self, run, wrs):
        client = self._client([_task()])
        run(yd_abort, client=client, task_id_list=["wr-a"])
        search = client.work_client.get_tasks.call_args.args[0]
        assert search.statuses == [
            TaskStatus.DOWNLOADING,
            TaskStatus.EXECUTING,
            TaskStatus.UPLOADING,
        ]

    def test_an_ambiguous_name_still_tries_the_namespace_reading(
        self, run, monkeypatch
    ):
        from yellowdog_cli.utils.entity_utils import AmbiguousNameError

        def lookup(client, name, namespace=None):
            if (namespace, name) == ("ns", "a"):
                raise AmbiguousNameError("two named 'a'")
            if (namespace, name) == ("a", "b"):
                return _wr(WR_ID_1, "b")
            return None

        monkeypatch.setattr(
            work_targets, "get_work_requirement_summary_by_name_or_id", lookup
        )
        client = self._client([_task()])
        out, _, _ = run(yd_abort, client=client, task_id_list=["a/b"])
        assert out == [_action(TASK_ID, "t1", "tasks", "abort", "aborted")]

    def test_an_ambiguous_name_with_no_other_reading_fails(self, run, monkeypatch):
        from yellowdog_cli.utils.entity_utils import AmbiguousNameError

        def lookup(client, name, namespace=None):
            if name == "a":
                raise AmbiguousNameError("two named 'a'")
            return None

        monkeypatch.setattr(
            work_targets, "get_work_requirement_summary_by_name_or_id", lookup
        )
        out, _, _ = run(yd_abort, client=self._client(), task_id_list=["a/b", "a"])
        assert [(r["name"], r["outcome"], r["error"]) for r in out] == [
            ("a/b", "failed", "two named 'a'"),
            ("a", "failed", "two named 'a'"),
        ]

    def test_a_ydid_of_the_wrong_kind_is_recorded_as_its_own_type(self, run):
        node = "ydid:node:000000:aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa"
        out, _, _ = run(yd_abort, client=self._client(), task_id_list=[node])
        assert (out[0]["type"], out[0]["outcome"]) == ("nodes", "failed")

    def test_a_task_not_found(self, run):
        client = self._client()
        client.work_client.get_task_by_id.side_effect = _http_error(404)
        out, _, _ = run(yd_abort, client=client, task_id_list=[TASK_ID])
        assert out == [
            _action(TASK_ID, None, "tasks", "abort", "failed", error="not found")
        ]
        assert run.exit_code == 6

    def test_declined_is_skipped(self, run, monkeypatch):
        monkeypatch.setattr(yd_abort, "select", lambda client, objects, **k: objects)
        client = self._client(by_id={TASK_ID: _task()})
        out, _, _ = run(
            yd_abort, client=client, confirm=False, yes=False, task_id_list=[TASK_ID]
        )
        assert out == [
            _action(TASK_ID, "t1", "tasks", "abort", "skipped", error="declined")
        ]
        client.work_client.cancel_task.assert_not_called()

    def test_tasks_not_selected_are_skipped(self, run, monkeypatch, wrs):
        monkeypatch.setattr(
            yd_abort, "select", lambda client, objects, **k: objects[:1]
        )
        client = self._client([_task(), _task(TASK_ID_2, "t2")])
        out, _, _ = run(yd_abort, client=client, yes=False, task_id_list=["wr-a"])
        assert out == [
            _action(TASK_ID_2, "t2", "tasks", "abort", "skipped", error="not selected"),
            _action(TASK_ID, "t1", "tasks", "abort", "aborted"),
        ]

    def test_tasks_in_a_work_requirement(self, run, wrs):
        client = self._client([_task()])
        out, _, _ = run(yd_abort, client=client, task_id_list=["wr-a"])
        assert out == [_action(TASK_ID, "t1", "tasks", "abort", "aborted")]

    def test_namespace_work_requirement_and_task_group(self, run, wrs):
        """
        'ns/wr/tg' is read without the namespace split raising ValueError.
        """
        client = self._client([_task()])
        out, _, _ = run(yd_abort, client=client, task_id_list=["ns/wr-a/tg-1"])
        assert out == [_action(TASK_ID, "t1", "tasks", "abort", "aborted")]
        assert wrs == [("ns", "wr-a")]
        search = client.work_client.get_tasks.call_args.args[0]
        assert search.taskGroupId == "tg-id"

    def test_work_requirement_and_task_group_is_tried_first(self, run, wrs):
        client = self._client([_task()])
        out, _, _ = run(yd_abort, client=client, task_id_list=["wr-a/tg-1"])
        assert out == [_action(TASK_ID, "t1", "tasks", "abort", "aborted")]
        assert wrs == [("ns", "wr-a")]

    def test_namespace_and_work_requirement(self, run, wrs):
        client = self._client([_task()])
        out, _, _ = run(yd_abort, client=client, task_id_list=["ns/wr-b"])
        assert out == [_action(TASK_ID, "t1", "tasks", "abort", "aborted")]
        assert wrs == [("ns", "ns"), ("ns", "wr-b")]
        search = client.work_client.get_tasks.call_args.args[0]
        assert search.workRequirementId == WR_ID_2

    def test_task_group_not_found_by_name(self, run, wrs):
        out, _, _ = run(yd_abort, client=self._client(), task_id_list=["wr-a/nope"])
        assert out == [
            _action(
                None, "wr-a/nope", "task-groups", "abort", "failed", error="not found"
            )
        ]

    def test_nothing_executing_keeps_stdout_a_document(self, run, wrs):
        """
        The message printed despite --quiet does not land on stdout too.
        """
        out, _, _ = run(
            yd_abort, client=self._client(), quiet=True, task_id_list=["wr-a"]
        )
        assert out == [
            _action(
                WR_ID_1,
                "wr-a",
                "work-requirements",
                "abort",
                "skipped",
                error="no running Tasks",
            )
        ]

    def test_task_group_lookup_failing_after_abort_is_still_aborted(
        self, run, wrs, monkeypatch
    ):
        def fails(client, wr_id):
            raise RuntimeError("lookup failed")

        monkeypatch.setattr(yd_abort, "get_task_groups_from_wr_by_id", fails)
        out, _, _ = run(yd_abort, client=self._client([_task()]), task_id_list=["wr-a"])
        assert out == [_action(TASK_ID, "t1", "tasks", "abort", "aborted")]

    def test_a_failing_lookup_does_not_stop_later_targets(self, run, wrs):
        client = self._client()
        client.work_client.get_tasks.side_effect = [
            RuntimeError("boom"),
            MagicMock(list_all=MagicMock(return_value=[_task()])),
        ]
        out, _, _ = run(yd_abort, client=client, task_id_list=["wr-a", "wr-b"])
        assert out == [
            _action(None, "wr-a", "work-requirements", "abort", "failed", error="boom"),
            _action(TASK_ID, "t1", "tasks", "abort", "aborted"),
        ]
        assert run.exit_code == 1

    def test_a_session_failure_attempts_nothing_further(self, run, wrs):
        client = self._client([_task(), _task(TASK_ID_2, "t2")])
        client.work_client.cancel_task.side_effect = _http_error(401)
        out, err, _ = run(yd_abort, client=client, task_id_list=["wr-a", "wr-b"])
        assert out == [
            _action(TASK_ID, "t1", "tasks", "abort", "failed", error="401 error"),
            _action(
                TASK_ID_2,
                "t2",
                "tasks",
                "abort",
                "skipped",
                error="not attempted: 401 error",
            ),
            _action(
                None,
                "wr-b",
                "work-requirements",
                "abort",
                "skipped",
                error="not attempted: 401 error",
            ),
        ]
        assert client.work_client.cancel_task.call_count == 1
        assert "Not attempting the remaining 2 items" in err
        # The session's failure, not a per-item one: its own exit code, and
        # reported once, by the command, not again by the wrapper
        assert run.exit_code == ExitCode.AUTHENTICATION
        assert err.count("401 error") == 1

    @pytest.fixture()
    def selected(self, monkeypatch):
        """
        With no targets, the Work Requirements selected from the scope:
        'wr-a' and 'wr-b', as the (unhashable) SDK summaries they are.
        """
        summaries = [_wr(WR_ID_1, "wr-a"), _wr(WR_ID_2, "wr-b")]
        monkeypatch.setattr(
            yd_abort,
            "get_filtered_work_requirement_summaries",
            lambda client, **kwargs: summaries,
        )
        monkeypatch.setattr(yd_abort, "select", lambda client, objects, **k: objects)

    @pytest.mark.parametrize(
        "failure, exit_code, wr_b",
        [
            # The next Work Requirement still tried, and failing too
            ("500", ExitCode.PLATFORM, "failed"),
            # The session's failure: nothing further attempted
            ("connection", ExitCode.CONNECTION, "skipped"),
        ],
    )
    def test_a_selected_work_requirements_failing_lookup_is_recorded(
        self, run, wrs, selected, failure, exit_code, wr_b
    ):
        client = self._client()
        client.work_client.get_tasks.side_effect = (
            _http_error(500) if failure == "500" else ConnectionError_("reset")
        )
        out, _, _ = run(yd_abort, client=client, task_id_list=[])
        assert [(r["name"], r["outcome"]) for r in out] == [
            ("wr-a", "failed"),
            ("wr-b", wr_b),
        ]
        assert run.exit_code == exit_code

    def test_duplicates_and_overlaps_are_aborted_once(self, run, wrs):
        client = self._client([_task()], by_id={TASK_ID: _task()})
        out, err, _ = run(
            yd_abort, client=client, task_id_list=[TASK_ID, "wr-a", "wr-a"]
        )
        assert out == [_action(TASK_ID, "t1", "tasks", "abort", "aborted")]
        assert client.work_client.cancel_task.call_count == 1
        assert "Ignoring 1 duplicate target" in err

    def test_a_pattern_aborts_in_each_work_requirement_it_matches(
        self, run, wrs, monkeypatch
    ):
        summaries = [_wr(WR_ID_1, "wr-a"), _wr(WR_ID_2, "wr-b")]
        monkeypatch.setattr(
            work_targets,
            "get_filtered_work_requirement_summaries",
            lambda client, name=None, namespace=None, **_: summaries,
        )
        client = self._client([])
        client.work_client.get_work_requirement_by_id.side_effect = {
            WR_ID_1: summaries[0],
            WR_ID_2: summaries[1],
        }.get
        run(yd_abort, client=client, task_id_list=["wr-*", WR_ID_1])
        searched = [
            call.args[0].workRequirementId
            for call in client.work_client.get_tasks.call_args_list
        ]
        # The ID named again after the pattern is not searched twice
        assert searched == [WR_ID_1, WR_ID_2]

    def test_a_pattern_matching_nothing_says_so(self, run, wrs, monkeypatch):
        monkeypatch.setattr(
            work_targets,
            "get_filtered_work_requirement_summaries",
            lambda client, **_: [],
        )
        out, _, _ = run(yd_abort, client=self._client(), task_id_list=["zz-*"])
        assert out == []
        assert run.exit_code in (None, 0)

    def test_targets_are_handled_in_the_order_given(self, run, wrs):
        client = self._client([_task()], by_id={TASK_ID_2: _task(TASK_ID_2, "t2")})
        out, _, _ = run(yd_abort, client=client, task_id_list=["wr-a", TASK_ID_2])
        assert [item["id"] for item in out] == [TASK_ID, TASK_ID_2]

    def test_work_requirement_id_in_another_namespace(self, run, wrs):
        client = self._client([_task()])
        client.work_client.get_work_requirement_by_id.return_value = _wr(
            WR_ID_1, "wr-elsewhere"
        )
        out, _, _ = run(yd_abort, client=client, task_id_list=[WR_ID_1])
        assert out == [_action(TASK_ID, "t1", "tasks", "abort", "aborted")]
        assert wrs == []

    def test_task_group_id_not_found_has_no_stray_quotes(self, run, monkeypatch):
        monkeypatch.setattr(
            yd_abort, "get_task_groups_from_wr_by_id", lambda client, wr_id: []
        )
        out, err, _ = run(yd_abort, client=self._client(), task_id_list=[TG_ID])
        assert out == [
            _action(TG_ID, None, "task-groups", "abort", "failed", error="not found")
        ]
        assert f"Task Group '{TG_ID}' not found" in err
        assert '"' not in err

    def test_another_kind_of_id_is_refused(self, run):
        out, _, client = run(yd_abort, task_id_list=[WP_ID])
        assert out[0]["outcome"] == "failed"
        assert "is a Worker Pool ID" in out[0]["error"]
        client.work_client.get_tasks.assert_not_called()


# ---------------------------------------------------------------------------
# yd-resize
# ---------------------------------------------------------------------------


class TestResize:
    def _args(self, **values):
        return {
            "compute_req_resize": False,
            "worker_pool_name": WP_ID,
            "worker_pool_size": 4,
            "auto_cr": False,
            "maintain_instance_count": None,
            **values,
        }

    @staticmethod
    def _pool(
        status=WorkerPoolStatus.RUNNING,
        expected=2,
        awaiting=False,
        min_nodes=0,
        max_nodes=10,
        configured=False,
    ) -> Any:
        if configured:
            return ConfiguredWorkerPool(
                id=WP_ID, name="wp-a", namespace="ns", status=status
            )
        pool = ProvisionedWorkerPool(
            id=WP_ID,
            name="wp-a",
            namespace="ns",
            status=status,
            expectedNodeCount=expected,
            awaitingNodes=awaiting,
            properties=SimpleNamespace(minNodes=min_nodes, maxNodes=max_nodes),
        )
        return pool

    def _client(self, pool=None):
        client = MagicMock()
        client.worker_pool_client.get_worker_pool_by_id.return_value = (
            pool or self._pool()
        )
        return client

    def _resized(self, outcome="resized", **extra):
        return _action(
            WP_ID,
            "wp-a",
            "worker-pools",
            "resize",
            outcome,
            targetInstanceCount=4,
            **extra,
        )

    def test_a_followed_pool_is_followed_until_resized(self, run, monkeypatch):
        # A resized pool stays alive, so '--follow' would run until Ctrl-C:
        # each stream (the pool's, and with -a its Compute Requirement's) ends
        # once that Compute Requirement is at its target again
        from yellowdog_cli.utils import capacity_wait

        pool = self._pool()
        pool.computeRequirementId = CR_ID
        reached: list = []
        monkeypatch.setattr(
            yd_resize,
            "capacity_reached",
            lambda ctx, done: reached.append(done) or (lambda cr: f"test of {cr}"),
        )
        monkeypatch.setattr(yd_resize, "follow_ids", MagicMock())
        run(yd_resize, client=self._client(pool), **self._args(), follow=True)
        settled = yd_resize.follow_ids.call_args.kwargs["settled"]
        assert reached == [capacity_wait.until_settled_again]
        assert settled(WP_ID) == settled(CR_ID) == f"test of {CR_ID}"

    def test_a_followed_configured_pool_has_nothing_to_settle(self, run, monkeypatch):
        monkeypatch.setattr(yd_resize, "follow_ids", MagicMock())
        run(
            yd_resize,
            client=self._client(self._pool(configured=True)),
            **self._args(),
            follow=True,
        )
        if yd_resize.follow_ids.called:
            assert yd_resize.follow_ids.call_args.kwargs["settled"] is None

    def test_a_worker_pool(self, run):
        out, _, client = run(yd_resize, client=self._client(), **self._args())
        assert out == [self._resized()]
        client.worker_pool_client.resize_worker_pool.assert_called_once()

    def test_dry_run(self, run):
        out, _, client = run(
            yd_resize, client=self._client(), **self._args(dry_run=True)
        )
        client.worker_pool_client.resize_worker_pool.assert_not_called()
        assert [r["outcome"] for r in out] == ["would resize"]

    def test_a_failure_is_still_reported(self, run):
        client = self._client()
        client.worker_pool_client.resize_worker_pool.side_effect = RuntimeError(
            "too big"
        )
        out, _, _ = run(yd_resize, client=client, **self._args())
        assert out == [self._resized("failed", error="too big")]

    @pytest.mark.parametrize(
        "pool_args, outcome, words",
        [
            ({"configured": True}, "failed", "Configured Worker Pool"),
            ({"status": WorkerPoolStatus.SHUTDOWN}, "skipped", "is SHUTDOWN"),
            ({"awaiting": True}, "failed", "awaiting Nodes"),
            ({"max_nodes": 3}, "failed", "outside"),
            ({"min_nodes": 5}, "failed", "outside"),
            ({"expected": 4}, "skipped", "already expects 4"),
        ],
    )
    def test_what_cannot_or_need_not_be_resized(self, run, pool_args, outcome, words):
        client = self._client(self._pool(**pool_args))
        out, _, _ = run(yd_resize, client=client, **self._args())
        client.worker_pool_client.resize_worker_pool.assert_not_called()
        assert out[0]["outcome"] == outcome
        assert words in out[0]["error"]
        assert run.exit_code == (1 if outcome == "failed" else 0)

    def test_a_worker_pool_not_found_is_recorded_and_exits_6(self, run):
        client = MagicMock()
        client.worker_pool_client.get_worker_pool_by_id.side_effect = _http_error(404)
        out, _, _ = run(yd_resize, client=client, **self._args())
        assert [(r["id"], r["outcome"]) for r in out] == [(WP_ID, "failed")]
        assert run.exit_code == 6

    def test_a_compute_requirement_by_name(self, run, monkeypatch):
        monkeypatch.setattr(
            entity_utils_module,
            "get_compute_requirement_summaries",
            lambda *a, **k: [_cr(CR_ID, "cr-a")],
        )
        out, _, _ = run(
            yd_resize, **self._args(compute_req_resize=True, worker_pool_name="cr-a")
        )
        assert out == [
            _action(
                CR_ID,
                "cr-a",
                "compute-requirements",
                "resize",
                "resized",
                targetInstanceCount=4,
            )
        ]

    def test_a_compute_requirement_id_in_another_namespace(self, run):
        client = MagicMock()
        client.compute_client.get_compute_requirement_by_id.return_value = (
            SimpleNamespace(
                id=CR_ID,
                name="cr-a",
                namespace="elsewhere",
                status=ComputeRequirementStatus.RUNNING,
                targetInstanceCount=2,
                expectedInstanceCount=2,
            )
        )
        out, _, _ = run(
            yd_resize,
            client=client,
            **self._args(compute_req_resize=True, worker_pool_name=CR_ID),
        )
        assert out[0]["outcome"] == "resized"
        client.compute_client.get_compute_requirement_summaries.assert_not_called()

    @staticmethod
    def _by_id(maintain=False, target=2) -> MagicMock:
        client = MagicMock()
        client.compute_client.get_compute_requirement_by_id.side_effect = lambda cr_id: (
            SimpleNamespace(
                id=CR_ID,
                name="cr-a",
                namespace="ns",
                status=ComputeRequirementStatus.RUNNING,
                targetInstanceCount=target,
                expectedInstanceCount=target,
                maintainInstanceCount=maintain,
            )
        )
        return client

    @pytest.mark.parametrize(
        "size, maintain, target, kept",
        [
            (None, True, 2, True),  # '--maintain' alone: the count kept
            (3, True, 3, True),  # both, in the one update
            (None, False, 2, False),  # '--no-maintain' on one maintained
        ],
    )
    def test_maintain_is_set_with_or_without_the_count(
        self, run, monkeypatch, size, maintain, target, kept
    ):
        monkeypatch.setattr(yd_resize, "owning_worker_pool", lambda ctx, cr: None)
        client = self._by_id(maintain=not maintain)
        out, _, _ = run(
            yd_resize,
            client=client,
            **self._args(
                compute_req_resize=True,
                worker_pool_name=CR_ID,
                worker_pool_size=size,
                maintain_instance_count=maintain,
            ),
        )
        ((sent,), _) = client.compute_client.update_compute_requirement.call_args
        assert sent.maintainInstanceCount is kept
        assert sent.targetInstanceCount == target
        assert out[0]["outcome"] == "resized"
        assert out[0]["maintainInstanceCount"] is maintain

    def test_nothing_to_change_is_skipped(self, run, monkeypatch):
        monkeypatch.setattr(yd_resize, "owning_worker_pool", lambda ctx, cr: None)
        client = self._by_id(maintain=True)
        out, _, _ = run(
            yd_resize,
            client=client,
            **self._args(
                compute_req_resize=True,
                worker_pool_name=CR_ID,
                worker_pool_size=None,
                maintain_instance_count=True,
            ),
        )
        client.compute_client.update_compute_requirement.assert_not_called()
        assert out[0]["outcome"] == "skipped"
        assert "its instance count maintained" in out[0]["error"]

    def test_maintain_on_a_worker_pools_compute_requirement_is_refused(
        self, run, monkeypatch
    ):
        monkeypatch.setattr(
            yd_resize,
            "owning_worker_pool",
            lambda ctx, cr: SimpleNamespace(name="pool-a"),
        )
        client = self._by_id()
        out, _, _ = run(
            yd_resize,
            client=client,
            **self._args(
                compute_req_resize=True,
                worker_pool_name=CR_ID,
                maintain_instance_count=True,
            ),
        )
        client.compute_client.update_compute_requirement.assert_not_called()
        assert out[0]["outcome"] == "failed"
        assert "belongs to Worker Pool 'pool-a'" in out[0]["error"]
        assert run.exit_code == 1

    @pytest.mark.parametrize(
        "command, argv, message",
        [
            (
                "yd computerequirement resize",
                ["cr-a", "--maintain", "--no-maintain"],
                "not be given together",
            ),
            ("yd computerequirement resize", ["cr-a"], "the new count is required"),
            (
                "yd workerpool resize",
                ["wp-a", "3", "--maintain"],
                "--maintain does not apply",
            ),
            ("yd-resize", ["wp-a", "3", "--maintain"], "a Compute Requirement alone"),
        ],
    )
    def test_the_command_line_refuses(self, command, argv, message, capsys):
        from yellowdog_cli.utils.args import CLIParser

        with pytest.raises(SystemExit):
            CLIParser(command=command, argv=argv)
        assert message in capsys.readouterr().err

    def test_the_command_line_takes_maintain_without_a_count(self):
        from yellowdog_cli.utils.args import CLIParser

        # '--compute-requirement' as the verb supplies it
        args = CLIParser(
            command="yd computerequirement resize",
            argv=["--compute-requirement", "cr-a", "--maintain"],
        )
        assert args.maintain_instance_count is True
        assert args.worker_pool_size is None

    def test_two_running_compute_requirements_of_a_name_are_ambiguous(
        self, run, monkeypatch
    ):
        monkeypatch.setattr(
            entity_utils_module,
            "get_compute_requirement_summaries",
            lambda *a, **k: [_cr(CR_ID, "cr-a"), _cr(CR_ID_2, "cr-a")],
        )
        out, _, client = run(
            yd_resize, **self._args(compute_req_resize=True, worker_pool_name="cr-a")
        )
        client.compute_client.update_compute_requirement.assert_not_called()
        assert out[0]["outcome"] == "failed"
        assert "please supply the ID" in out[0]["error"]
        assert run.exit_code == 1

    def test_a_compute_requirement_not_running_is_skipped(self, run, monkeypatch):
        monkeypatch.setattr(
            entity_utils_module,
            "get_compute_requirement_summaries",
            lambda *a, **k: [
                _cr(CR_ID, "cr-a", status=ComputeRequirementStatus.STOPPED)
            ],
        )
        out, _, _ = run(
            yd_resize, **self._args(compute_req_resize=True, worker_pool_name="cr-a")
        )
        assert out[0]["outcome"] == "skipped"
        assert "is STOPPED" in out[0]["error"]

    @pytest.fixture
    def by_name(self, monkeypatch):
        """
        The arguments resizing Compute Requirement 'cr-a', which the
        listing finds RUNNING; the wait itself replaced by a mock.
        """
        monkeypatch.setattr(
            entity_utils_module,
            "get_compute_requirement_summaries",
            lambda *a, **k: [_cr(CR_ID, "cr-a")],
        )
        monkeypatch.setattr(yd_resize, "wait_for_capacity", MagicMock())
        return self._args(compute_req_resize=True, worker_pool_name="cr-a")

    def test_follow_ends_once_resized(self, run, by_name, monkeypatch):
        from yellowdog_cli.utils import capacity_wait

        monkeypatch.setattr(
            yd_resize,
            "capacity_reached",
            lambda ctx, done: lambda cr: (done, cr),
        )
        monkeypatch.setattr(yd_resize, "follow_events", MagicMock())
        run(yd_resize, **by_name, follow=True)
        assert yd_resize.follow_events.call_args.kwargs["settled"] == (
            capacity_wait.until_settled,
            CR_ID,
        )

    def test_wait_waits_for_the_resized_compute_requirement(self, run, by_name):
        out, _, _ = run(yd_resize, **by_name, wait=True, timeout=60)
        assert out[0]["outcome"] == "resized"
        yd_resize.wait_for_capacity.assert_called_once_with(ANY, [CR_ID], 60)

    @pytest.mark.parametrize("values", [{}, {"dry_run": True}])
    def test_no_wait_without_the_option_or_under_dry_run(self, run, by_name, values):
        run(yd_resize, **by_name, wait=bool(values), **values)
        yd_resize.wait_for_capacity.assert_not_called()

    def test_a_timed_out_wait_keeps_the_record_and_exits_1(self, run, by_name):
        from yellowdog_cli.utils.capacity_wait import CapacityWaitTimeout

        yd_resize.wait_for_capacity.side_effect = CapacityWaitTimeout("timed out")
        out, _, _ = run(yd_resize, **by_name, wait=True, timeout=5)
        assert [r["outcome"] for r in out] == ["resized"]
        assert run.exit_code == 1

    def test_a_negative_size_is_a_usage_error(self, capsys):
        from yellowdog_cli.utils.command_registry import COMMANDS, build_parser

        parser = build_parser(COMMANDS["yd-resize"], prog="yd-resize")
        assert parser.parse_args(["wp", "0"]).worker_pool_size == 0
        with pytest.raises(SystemExit) as exit_info:
            parser.parse_args(["wp", "-1"])
        assert exit_info.value.code == 2

    def test_a_401_looking_up_the_name_is_recorded_and_reaches_the_wrapper(self, run):
        # Not a 'not found': recorded as the target's failure, as every other
        # action command records one, and classified by the wrapper (exit 4)
        client = MagicMock()
        client.worker_pool_client.get_worker_pool_by_name.side_effect = _http_error(401)
        out, _, _ = run(yd_resize, client=client, **self._args(worker_pool_name="wp-a"))
        assert [(r["name"], r["outcome"]) for r in out] == [("wp-a", "failed")]
        assert "401" in out[0]["error"]
        assert run.exit_code == 4

    def test_a_connection_failure_fetching_a_compute_requirement_is_recorded(self, run):
        client = MagicMock()
        client.compute_client.get_compute_requirement_by_id.side_effect = (
            ConnectionError_("gone")
        )
        out, _, _ = run(
            yd_resize,
            client=client,
            **self._args(worker_pool_name=CR_ID, compute_req_resize=True),
        )
        assert [(r["id"], r["outcome"]) for r in out] == [(CR_ID, "failed")]
        assert run.exit_code == ExitCode.CONNECTION


def _http_error(status: int) -> HTTPError:
    response = Response()
    response.status_code = status
    return HTTPError(f"{status} error", response=response)


class TestWorkerPoolIdByName:
    def test_a_404_is_not_found(self):
        client = MagicMock()
        client.worker_pool_client.get_worker_pool_by_name.side_effect = _http_error(404)
        assert get_worker_pool_id_by_name(client, "wp-a", "ns") is None

    def test_any_other_failure_is_raised(self):
        client = MagicMock()
        error = _http_error(401)
        client.worker_pool_client.get_worker_pool_by_name.side_effect = error
        with pytest.raises(HTTPError) as raised:
            get_worker_pool_id_by_name(client, "wp-a", "ns")
        assert raised.value is error


# ---------------------------------------------------------------------------
# yd-boost
# ---------------------------------------------------------------------------


class TestBoost:
    @staticmethod
    def _client(descriptions=None, boost=None) -> MagicMock:
        """
        A client whose Allowances exist with the descriptions given (by ID;
        every ID by default, described 'budget'), boosting as 'boost' says.
        """
        client = MagicMock()

        def get(allowance_id):
            if descriptions is not None and allowance_id not in descriptions:
                raise HTTPError("404", response=_response(404))
            description = (descriptions or {}).get(allowance_id, "budget")
            return SimpleNamespace(id=allowance_id, description=description)

        client.allowances_client.get_allowance_by_id.side_effect = get
        if boost is not None:
            client.allowances_client.boost_allowance_by_id.side_effect = boost
        else:
            client.allowances_client.boost_allowance_by_id.return_value = (
                SimpleNamespace(remainingHours=None)
            )
        return client

    def test_boosted_with_the_description(self, run):
        out, _, _ = run(
            yd_boost,
            client=self._client(),
            boost_hours=2,
            allowance_list=[ALLOWANCE_ID],
        )
        assert out == [
            _action(
                ALLOWANCE_ID,
                None,
                "allowances",
                "boost",
                "boosted",
                hours=2,
                description="budget",
                remainingHours=None,
            )
        ]

    def test_a_malformed_id_is_a_usage_error(self, capsys):
        from yellowdog_cli.utils.command_registry import (
            COMMANDS,
            build_parser,
            check_allowance_ids,
        )

        parser = build_parser(COMMANDS["yd-boost"], prog="yd-boost")
        args = parser.parse_args(["2", ALLOWANCE_ID, "*gpu*", "not-an-id"])
        with pytest.raises(SystemExit) as exit_info:
            check_allowance_ids(args, parser)
        assert exit_info.value.code == 2
        assert (
            "not a YellowDog Allowance ID or a description pattern: 'not-an-id'"
            in capsys.readouterr().err
        )

    @staticmethod
    def _listing(client: MagicMock, descriptions: dict) -> None:
        """
        The Allowances a search finds: their IDs and descriptions.
        """
        client.allowances_client.get_allowances.return_value.list_all.return_value = [
            SimpleNamespace(id=allowance_id, description=description)
            for allowance_id, description in descriptions.items()
        ]

    def test_a_pattern_boosts_each_allowance_whose_description_matches(self, run):
        client = self._client()
        self._listing(
            client,
            {ALLOWANCE_ID: "gpu budget", ALLOWANCE_ID_2: "cpu", ALLOWANCE_ID_3: None},
        )
        out, _, _ = run(
            yd_boost,
            client=client,
            boost_hours=2,
            allowance_list=["*gpu*", ALLOWANCE_ID],
        )
        assert [(r["id"], r["outcome"]) for r in out] == [(ALLOWANCE_ID, "boosted")]
        # Found by the search, so not fetched again
        client.allowances_client.get_allowance_by_id.assert_not_called()

    def test_a_pattern_is_matched_case_sensitively(self, run):
        client = self._client()
        self._listing(client, {ALLOWANCE_ID: "GPU budget"})
        out, _, _ = run(
            yd_boost, client=client, boost_hours=2, allowance_list=["*gpu*"]
        )
        assert out == []
        client.allowances_client.boost_allowance_by_id.assert_not_called()

    def test_a_pattern_matching_nothing_says_so(self, run, monkeypatch):
        said: list[str] = []
        monkeypatch.setattr(action_runner_module, "print_info", said.append)
        client = self._client()
        self._listing(client, {ALLOWANCE_ID: "cpu"})
        out, _, _ = run(
            yd_boost,
            client=client,
            boost_hours=2,
            allowance_list=["*gpu*", ALLOWANCE_ID_2],
        )
        assert said == ["No Allowances have a description matching '*gpu*'"]
        assert [(r["id"], r["outcome"]) for r in out] == [(ALLOWANCE_ID_2, "boosted")]
        assert run.exit_code in (None, 0)

    def test_a_missing_one_fails_before_anything_is_boosted(self, run):
        client = self._client({ALLOWANCE_ID: "a"})
        out, _, _ = run(
            yd_boost,
            client=client,
            boost_hours=2,
            allowance_list=[ALLOWANCE_ID_2, ALLOWANCE_ID],
        )
        assert [(r["id"], r["outcome"]) for r in out] == [
            (ALLOWANCE_ID_2, "failed"),
            (ALLOWANCE_ID, "boosted"),
        ]
        assert out[0]["error"] == f"Cannot find Allowance {ALLOWANCE_ID_2}"
        # Its one failure's cause
        assert run.exit_code == 6

    def test_a_refused_boost_exits_5(self, run):
        def refused(allowance_id, hours):
            raise HTTPError("403", response=_response(403))

        out, err, _ = run(
            yd_boost,
            client=self._client(boost=refused),
            boost_hours=2,
            allowance_list=[ALLOWANCE_ID, ALLOWANCE_ID_2],
        )
        assert [r["outcome"] for r in out] == ["failed", "failed"]
        assert run.exit_code == 5
        # What to check, said once for both
        assert err.count("required permissions") == 1

    def test_one_confirmation_shows_the_descriptions(self, run, monkeypatch):
        asked: list[str] = []
        monkeypatch.setattr(
            yd_boost,
            "confirm_items",
            lambda question, items, record: asked.append(question) and False,
        )
        run(
            yd_boost,
            client=self._client({ALLOWANCE_ID: "gpu budget", ALLOWANCE_ID_2: None}),
            boost_hours=2,
            allowance_list=[ALLOWANCE_ID, ALLOWANCE_ID_2],
        )
        assert asked == [
            f"Boost 2 Allowances by 2 hours ({ALLOWANCE_ID} ('gpu budget'),"
            f" {ALLOWANCE_ID_2})?"
        ]

    def test_remaining_hours_are_recorded(self, run):
        client = self._client(boost=lambda *a: SimpleNamespace(remainingHours=12.5))
        out, _, _ = run(
            yd_boost, client=client, boost_hours=2, allowance_list=[ALLOWANCE_ID]
        )
        assert out[0]["remainingHours"] == 12.5

    def test_a_repeated_id_is_boosted_once(self, run):
        out, _, client = run(
            yd_boost,
            client=self._client(),
            boost_hours=2,
            allowance_list=[ALLOWANCE_ID, ALLOWANCE_ID],
        )
        assert client.allowances_client.boost_allowance_by_id.call_count == 1
        assert [item["outcome"] for item in out] == ["boosted"]

    def test_an_authentication_failure_stops_the_rest(self, run):
        def boost(*args):
            raise HTTPError("401 Unauthorized", response=_response(401))

        client = self._client(boost=boost)
        out, _, _ = run(
            yd_boost,
            client=client,
            boost_hours=2,
            allowance_list=[ALLOWANCE_ID, ALLOWANCE_ID_2, ALLOWANCE_ID_3],
        )
        assert client.allowances_client.boost_allowance_by_id.call_count == 1
        assert [item["outcome"] for item in out] == ["failed", "skipped", "skipped"]
        assert out[1]["error"].startswith("not attempted:")
        assert out[1]["description"] == "budget"
        # The session's failure: its own exit code, the cause in the record
        assert run.exit_code == ExitCode.AUTHENTICATION

    def test_an_authentication_failure_while_fetching_stops_the_rest(self, run):
        client = self._client()
        client.allowances_client.get_allowance_by_id.side_effect = HTTPError(
            "401 Unauthorized", response=_response(401)
        )
        out, _, _ = run(
            yd_boost,
            client=client,
            boost_hours=2,
            allowance_list=[ALLOWANCE_ID, ALLOWANCE_ID_2],
        )
        client.allowances_client.boost_allowance_by_id.assert_not_called()
        assert [item["outcome"] for item in out] == ["failed", "skipped"]
        assert run.exit_code == ExitCode.AUTHENTICATION

    def test_a_failure_of_one_allowance_does_not_stop_the_rest(self, run):
        results = iter([HTTPError("500", response=_response(500)), SimpleNamespace()])

        def boost(*args):
            result = next(results)
            if isinstance(result, Exception):
                raise result
            return result

        client = self._client(boost=boost)
        out, _, _ = run(
            yd_boost,
            client=client,
            boost_hours=2,
            allowance_list=[ALLOWANCE_ID, ALLOWANCE_ID_2],
        )
        assert [item["outcome"] for item in out] == ["failed", "boosted"]
        # Its one failure's cause: the Platform's (5xx)
        assert run.exit_code == 7

    @pytest.mark.parametrize(
        "hours, shown",
        [(1, "1 hour"), (10, "10 hours"), (2.5, "2.50 hours"), (1000, "1,000 hours")],
    )
    def test_hours_are_worded_by_number(self, hours, shown):
        assert yd_boost._hours(hours) == shown

    @pytest.mark.parametrize("hours", ["0", "-5"])
    def test_hours_below_one_are_a_usage_error(self, hours, capsys):
        from yellowdog_cli.utils.command_registry import COMMANDS, build_parser

        parser = build_parser(COMMANDS["yd-boost"], prog="yd-boost")
        with pytest.raises(SystemExit) as exit_info:
            parser.parse_args([hours, ALLOWANCE_ID])
        assert exit_info.value.code == 2
        assert "must be a positive integer" in capsys.readouterr().err

    def test_declined_is_skipped(self, run):
        out, _, _ = run(
            yd_boost,
            client=self._client(),
            confirm=False,
            boost_hours=2,
            allowance_list=[ALLOWANCE_ID],
        )
        assert out == [
            _action(
                ALLOWANCE_ID,
                None,
                "allowances",
                "boost",
                "skipped",
                hours=2,
                description="budget",
            )
        ]


# ---------------------------------------------------------------------------
# yd-start / yd-hold
# ---------------------------------------------------------------------------


class TestStartHold:
    @pytest.mark.parametrize(
        "command, status, action, outcome",
        [
            (yd_start, WorkRequirementStatus.HELD, "start", "started"),
            (yd_hold, WorkRequirementStatus.RUNNING, "hold", "held"),
        ],
    )
    def test_tag_path(self, run, monkeypatch, command, status, action, outcome):
        monkeypatch.setattr(
            shc_module,
            "get_filtered_work_requirement_summaries",
            lambda *a, **k: [_wr(WR_ID_1, "wr-a", status)],
        )
        out, _, _ = run(shc_module, command, work_requirement_names=[])
        assert out == [_action(WR_ID_1, "wr-a", "work-requirements", action, outcome)]

    def test_by_name_in_the_wrong_state_is_skipped(self, run, monkeypatch):
        monkeypatch.setattr(
            entity_utils_module,
            "get_filtered_work_requirement_summaries",
            lambda *a, **k: [_wr(WR_ID_1, "wr-a", WorkRequirementStatus.RUNNING)],
        )
        out, _, _ = run(shc_module, yd_start, work_requirement_names=["wr-a"])
        assert out == [
            _action(
                WR_ID_1,
                "wr-a",
                "work-requirements",
                "start",
                "skipped",
                error="Work Requirement 'ns/wr-a' is RUNNING, not HELD",
            )
        ]


# ---------------------------------------------------------------------------
# yd-compute-stop / -start / -restart / -deprovision / -reprovision
# ---------------------------------------------------------------------------


class TestComputeActions:
    def test_stop_tag_path(self, run, monkeypatch):
        monkeypatch.setattr(
            cac_module,
            "get_compute_requirement_summaries",
            lambda *a, **k: [_cr(CR_ID, "cr-a")],
        )
        out, _, _ = run(
            cac_module, yd_compute_stop, compute_requirements_instances_or_nodes=[]
        )
        assert out == [
            _action(CR_ID, "cr-a", "compute-requirements", "stop", "stopped")
        ]

    def test_restart_an_instance(self, run, monkeypatch):
        instance = MagicMock(status=InstanceStatus.RUNNING)
        monkeypatch.setattr(cac_module, "get_instance_by_id", lambda *a, **k: instance)
        out, _, _ = run(
            cac_module,
            yd_compute_restart,
            compute_requirements_instances_or_nodes=[f"{CR_ID}.{INSTANCE_ID}"],
        )
        assert out == [
            _action(
                f"{CR_ID}.{INSTANCE_ID}",
                INSTANCE_ID,
                "instances",
                "restart",
                "restarted",
            )
        ]

    def test_deprovision_an_instance(self, run, monkeypatch):
        instance = MagicMock(status=InstanceStatus.RUNNING)
        monkeypatch.setattr(cac_module, "get_instance_by_id", lambda *a, **k: instance)
        out, _, _ = run(
            cac_module,
            yd_compute_deprovision,
            compute_requirements_instances_or_nodes=[f"{CR_ID}.{INSTANCE_ID}"],
        )
        assert out == [
            _action(
                f"{CR_ID}.{INSTANCE_ID}",
                INSTANCE_ID,
                "instances",
                "deprovision",
                "deprovisioned",
            )
        ]

    def test_reprovision_tag_path(self, run, monkeypatch):
        monkeypatch.setattr(
            cac_module,
            "get_compute_requirement_summaries",
            lambda *a, **k: [_cr(CR_ID, "cr-a")],
        )
        out, _, _ = run(
            cac_module,
            yd_compute_reprovision,
            compute_requirements_instances_or_nodes=[],
        )
        assert out == [
            _action(
                CR_ID, "cr-a", "compute-requirements", "reprovision", "reprovisioned"
            )
        ]

    def test_a_compute_requirement_by_id_declined(self, run, monkeypatch):
        client = MagicMock()
        client.compute_client.get_compute_requirement_by_id.return_value = (
            SimpleNamespace(
                id=CR_ID, name="cr-a", status=ComputeRequirementStatus.RUNNING
            )
        )
        out, _, _ = run(
            cac_module,
            yd_compute_stop,
            confirm=False,
            client=client,
            compute_requirements_instances_or_nodes=[CR_ID],
        )
        assert out == [
            _action(CR_ID, "cr-a", "compute-requirements", "stop", "skipped")
        ]


# ---------------------------------------------------------------------------
# An interactive selection under '--json'
# ---------------------------------------------------------------------------


class TestInteractiveSelection:
    def test_stdout_holds_only_the_document(self, run, monkeypatch):
        monkeypatch.setattr(
            yd_cancel,
            "get_filtered_work_requirement_summaries",
            lambda *a, **k: [_wr(WR_ID_1, "wr-a"), _wr(WR_ID_2, "wr-b")],
        )
        monkeypatch.setattr(interactive_module, "_get_user_input", lambda p: "2")
        out, err, _ = run(yd_cancel, interactive=True, work_requirement_names=[])
        # The document parsed, so stdout held nothing else; the numbered
        # list the selection was made from went to stderr
        assert out == [
            _action(WR_ID_2, "wr-b", "work-requirements", "cancel", "cancelled")
        ]
        assert "wr-a" in err and "wr-b" in err


# ===========================================================================
# The creators: yd-create and yd-remove record an array of
# {"resource", "name", "id", "action"}; yd-submit, yd-provision and
# yd-instantiate record one object {"id", "name", "namespace", "type"}
# ===========================================================================

KEYRING_ID = "ydid:keyring:000000:88888888-8888-8888-8888-888888888888"
GROUP_ID = "ydid:group:000000:99999999-9999-9999-9999-999999999999"
APP_ID = "ydid:app:000000:99999999-9999-9999-9999-999999999999"

_CREATOR_DEFAULTS = {
    "show_keyring_passwords": False,
    "regenerate_app_keys": False,
    "match_allowances_by_description": False,
    "jsonnet_dry_run": False,
    "ids": False,
}


def _resource(resource, name, id_, action, **extra) -> dict:
    return {"resource": resource, "name": name, "id": id_, "action": action, **extra}


def _keyring_and_policy() -> list[dict]:
    return [
        {"resource": "Keyring", "name": "kr", "description": "d"},
        {"resource": "NamespacePolicy", "namespace": "ns1", "autoscalingMaxNodes": 5},
    ]


@pytest.fixture()
def run_create(run, monkeypatch):
    """
    run_create(resources, existing_keyring=None, client=None, **args): drive
    yd-create's main() over 'resources', with the Keyring lookup patched.
    """
    import yellowdog_cli.create as create_command
    import yellowdog_cli.utils.resource_creation as yd_create

    def _run(resources, existing_keyring=None, client=None, **values):
        monkeypatch.setattr(
            create_command, "load_resource_specifications", lambda *a, **k: resources
        )
        monkeypatch.setattr(
            yd_create, "get_keyring_summary_by_name", lambda *a: existing_keyring
        )
        if client is None:
            client = MagicMock()
            client.keyring_client.add_keyring.return_value = SimpleNamespace(
                keyring=SimpleNamespace(id=KEYRING_ID), keyringPassword="pw"
            )
            client.keyring_client.update_keyring.return_value = SimpleNamespace(
                id=KEYRING_ID
            )
            # No existing Namespace Policy
            client.namespaces_client.get_namespace_policy.side_effect = _http_error(404)
        return run(
            yd_create,
            main_module=create_command,
            client=client,
            also=(create_command,),
            **{**_CREATOR_DEFAULTS, **values},
        )

    return _run


class TestCreate:
    def test_created(self, run_create):
        out, _, _ = run_create(_keyring_and_policy())
        assert out == [
            _resource("Keyring", "kr", KEYRING_ID, "created"),
            _resource("NamespacePolicy", "ns1", None, "created"),
        ]

    def test_updated(self, run_create):
        out, _, _ = run_create(
            _keyring_and_policy()[:1], existing_keyring=SimpleNamespace(id=KEYRING_ID)
        )
        assert out == [_resource("Keyring", "kr", KEYRING_ID, "updated")]

    def test_an_existing_policy_is_updated(self, run_create):
        client = MagicMock()  # get_namespace_policy() finds one
        out, _, _ = run_create(_keyring_and_policy()[1:], client=client)
        assert out == [_resource("NamespacePolicy", "ns1", None, "updated")]

    def test_declined_update_is_skipped(self, run, monkeypatch):
        import yellowdog_cli.create as create_command
        import yellowdog_cli.utils.resource_creation as yd_create

        resources = _keyring_and_policy()[:1]
        monkeypatch.setattr(
            create_command, "load_resource_specifications", lambda *a, **k: resources
        )
        monkeypatch.setattr(
            yd_create,
            "get_keyring_summary_by_name",
            lambda *a: SimpleNamespace(id=KEYRING_ID),
        )
        out, _, client = run(
            yd_create,
            main_module=create_command,
            confirm=False,
            also=(create_command,),
            **_CREATOR_DEFAULTS,
        )
        assert out == [_resource("Keyring", "kr", KEYRING_ID, "skipped")]
        client.keyring_client.update_keyring.assert_not_called()

    def test_a_failure_is_recorded_and_the_run_continues(self, run_create):
        client = MagicMock()
        client.keyring_client.add_keyring.side_effect = RuntimeError("boom")
        client.namespaces_client.get_namespace_policy.side_effect = _http_error(404)
        out, _, _ = run_create(_keyring_and_policy(), client=client)
        assert out == [
            _resource("Keyring", "kr", None, "failed", error="boom"),
            _resource("NamespacePolicy", "ns1", None, "created"),
        ]

    def test_an_unknown_resource_type_fails(self, run_create):
        out, _, _ = run_create([{"resource": "Nonsense", "name": "x"}])
        assert out[0]["resource"] == "Nonsense" and out[0]["action"] == "failed"
        assert "Unknown resource type" in out[0]["error"]

    def test_keyring_password_only_when_asked_for(self, run_create):
        out, _, _ = run_create(_keyring_and_policy()[:1])
        assert "password" not in out[0]
        reset_results()
        out, _, _ = run_create(_keyring_and_policy()[:1], show_keyring_passwords=True)
        assert out == [_resource("Keyring", "kr", KEYRING_ID, "created", password="pw")]

    def test_quiet_json_is_only_the_json(self, run_create):
        # The bare IDs '--quiet' prints would break the document
        out, _, _ = run_create(_keyring_and_policy(), quiet=True)
        assert [r["action"] for r in out] == ["created", "created"]

    def test_dry_run_is_the_processed_specifications(self, run_create):
        allowance = {
            "resource": "Allowance",
            "type": "co.yellowdog.platform.model.AccountAllowance",
            "description": "al",
            "effectiveFrom": "Now",
            "resetType": "NONE",
            "limitEnforcement": "SOFT",
            "monitoredStatuses": ["RUNNING"],
            "allowedHours": 1,
        }
        out, _, client = run_create([*_keyring_and_policy(), allowance], dry_run=True)
        # One document: the array of processed specifications, each keeping
        # its 'resource' (first), so a mixed file's array is still typed --
        # the Allowance's included, which is shown from its own creator
        assert [next(iter(r)) for r in out] == ["resource"] * 3
        assert out[:2] == [
            {"resource": "Keyring", "name": "kr", "description": "d"},
            {
                "resource": "NamespacePolicy",
                "namespace": "ns1",
                "autoscalingMaxNodes": 5,
            },
        ]
        assert out[2]["resource"] == "Allowance"
        assert out[2]["description"] == "al"
        client.keyring_client.add_keyring.assert_not_called()

    def test_dry_run_records_the_template_branches(self, run_create):
        # The Compute Source Template and Compute Requirement Template
        # branches call _show_dry_run_specification() themselves, after
        # their own processing, rather than from the generic dispatch loop
        # every other resource type goes through -- so they need their own
        # coverage of the 'resource' key. Neither specification here needs
        # an image or Compute Source Template name resolved (no 'imageId',
        # and a dynamic template has no 'sources'), so nothing but
        # '_get_model_object' -- the real validation -- runs.
        source_template = {
            "resource": "ComputeSourceTemplate",
            "namespace": "ns1",
            "description": "minimal source template",
            "source": {
                "type": "co.yellowdog.platform.model.SimulatorComputeSource",
                "name": "sim-source",
            },
        }
        requirement_template = {
            "resource": "ComputeRequirementTemplate",
            "type": "co.yellowdog.platform.model.ComputeRequirementDynamicTemplate",
            "name": "dynamic-template",
            "namespace": "ns1",
            "strategyType": "co.yellowdog.platform.model.SplitProvisionStrategy",
        }
        out, _, client = run_create(
            [source_template, requirement_template], dry_run=True
        )
        assert [next(iter(r)) for r in out] == ["resource", "resource"]
        assert out[0]["resource"] == RN_SOURCE_TEMPLATE
        assert out[1]["resource"] == RN_REQUIREMENT_TEMPLATE
        client.compute_client.add_compute_source_template.assert_not_called()
        client.compute_client.add_compute_requirement_template.assert_not_called()

    def test_jsonnet_dry_run_is_an_array_of_files(self, run, monkeypatch, tmp_path):
        import yellowdog_cli.create as create_command
        import yellowdog_cli.utils.file_substitution as file_module
        import yellowdog_cli.utils.load_resources as load_resources_module
        import yellowdog_cli.utils.resource_creation as yd_create
        from yellowdog_cli.utils.check_imports import check_jsonnet_import

        try:
            check_jsonnet_import()
        except ImportError as exc:  # The optional 'jsonnet' extra
            pytest.skip(str(exc))
        files = []
        for index in (1, 2):
            path = tmp_path / f"r{index}.jsonnet"
            path.write_text(f'{{resource: "Keyring", name: "kr{index}"}}')
            files.append(str(path))
        out, _, _ = run(
            yd_create,
            main_module=create_command,
            also=(load_resources_module, file_module, create_command),
            **{
                **_CREATOR_DEFAULTS,
                "jsonnet_dry_run": True,
                "resource_specifications": files,
            },
        )
        assert out == [
            {"resource": "Keyring", "name": "kr1"},
            {"resource": "Keyring", "name": "kr2"},
        ]


class TestRemove:
    @pytest.fixture()
    def run_remove(self, run, monkeypatch):
        import yellowdog_cli.remove as remove_command
        import yellowdog_cli.utils.resource_removal as yd_remove

        def _run(resources=(), confirm=True, client=None, **values):
            monkeypatch.setattr(
                remove_command,
                "load_resource_specifications",
                lambda *a, **k: list(resources),
            )
            monkeypatch.setattr(
                yd_remove,
                "get_group_id_by_name",
                lambda client, name: GROUP_ID if name == "g1" else None,
            )
            return run(
                yd_remove,
                main_module=remove_command,
                also=(remove_command,),
                confirm=confirm,
                client=client,
                **{**_CREATOR_DEFAULTS, **values},
            )

        return _run

    def test_removed_and_not_found(self, run_remove):
        out, _, _ = run_remove(
            [
                {"resource": "Group", "name": "g1"},
                {"resource": "Group", "name": "missing"},
            ]
        )
        assert out == [
            _resource("Group", "g1", GROUP_ID, "removed"),
            _resource("Group", "missing", None, "skipped"),
        ]

    def test_declined_is_skipped(self, run_remove):
        out, _, client = run_remove(
            [{"resource": "Group", "name": "g1"}], confirm=False
        )
        assert out == [_resource("Group", "g1", GROUP_ID, "skipped")]
        client.account_client.delete_group.assert_not_called()

    def test_a_failure_is_recorded(self, run_remove):
        client = MagicMock()
        client.account_client.delete_group.side_effect = RuntimeError("in use")
        out, _, _ = run_remove([{"resource": "Group", "name": "g1"}], client=client)
        assert out[0]["action"] == "failed" and "in use" in out[0]["error"]
        assert out[0]["name"] == "g1"

    def test_by_id(self, run_remove):
        client = MagicMock()
        client.account_client.get_group.return_value = SimpleNamespace(name="g1")
        client.account_client.get_application.side_effect = _http_error(404)
        out, _, _ = run_remove(
            ids=True, resource_specifications=[GROUP_ID, APP_ID], client=client
        )
        assert out[0] == _resource("Group", "g1", GROUP_ID, "removed")
        assert out[1]["id"] == APP_ID and out[1]["action"] == "failed"
        assert out[1]["error"] == f"Cannot find Application {APP_ID}"

    def test_an_allowance_by_description_without_one_is_skipped(self, run_remove):
        # Recorded by the display name remove_resources() read, as every
        # other branch is: the description, so null when there is none
        out, _, _ = run_remove(
            [{"resource": "Allowance", "type": "AccountAllowance"}],
            match_allowances_by_description=True,
        )
        assert out == [_resource("Allowance", None, None, "skipped")]

    def test_a_404_on_a_namespace_policy_is_skipped(self, run_remove):
        client = MagicMock()
        client.namespaces_client.get_namespace_policy.side_effect = _http_error(404)
        out, _, _ = run_remove(
            [{"resource": "NamespacePolicy", "namespace": "ns1"}], client=client
        )
        assert out == [_resource("NamespacePolicy", "ns1", None, "skipped")]

    def test_a_401_on_a_namespace_policy_is_a_failure(self, run, run_remove):
        # Not a 'not found': the existence check's failure is recorded as
        # 'failed' with its cause, and being an authentication failure it
        # stops the run, which exits 4
        client = MagicMock()
        client.namespaces_client.get_namespace_policy.side_effect = _http_error(401)
        out, _, _ = run_remove(
            [{"resource": "NamespacePolicy", "namespace": "ns1"}], client=client
        )
        assert len(out) == 1
        assert out[0]["resource"] == "NamespacePolicy"
        assert out[0]["action"] == "failed"
        assert "401" in out[0]["error"]
        assert run.exit_code == 4


# ---------------------------------------------------------------------------
# yd-submit / yd-provision / yd-instantiate: one object
# ---------------------------------------------------------------------------


class TestSubmit:
    @pytest.fixture()
    def run_submit(self, run, monkeypatch):
        import dataclasses

        import yellowdog_cli.submit as yd_submit

        monkeypatch.setattr(
            yd_submit,
            "CONFIG_WR",
            dataclasses.replace(
                lazy_value(yd_submit.CONFIG_WR),
                wr_data_file=None,
                csv_files=None,
                wr_name=None,
            ),
        )
        monkeypatch.setattr(yd_submit, "RcloneUploadedFiles", MagicMock())
        monkeypatch.setattr(
            yd_submit, "update_config_work_requirement_object", lambda c: c
        )
        monkeypatch.setattr(yd_submit, "link_entity", lambda *a: "[link]")

        def _run(**values):
            client = MagicMock()

            def _add(work_requirement):
                work_requirement.id = WR_ID_1
                return work_requirement

            client.work_client.add_work_requirement.side_effect = _add
            return run(
                yd_submit,
                client=client,
                **{
                    "upgrade_rclone": False,
                    "which_rclone": False,
                    "json_raw": None,
                    "work_req_file": None,
                    "work_requirement_file_positional": None,
                    "csv_files": None,
                    "process_csv_only": False,
                    "content_path": None,
                    "add_to": None,
                    "empty": True,
                    "hold": False,
                    "progress": False,
                    **values,
                },
            )

        return _run

    def test_the_created_work_requirement(self, run_submit):
        out, _, _ = run_submit()
        assert set(out) == {"id", "name", "namespace", "type"}
        assert out["id"] == WR_ID_1
        assert out["namespace"] == "ns"
        assert out["type"] == "work-requirements"
        assert out["name"]

    @pytest.mark.parametrize(
        "configured, named",
        [
            ({"wr_data_file": "wr.json"}, "'wr.json'"),
            ({"csv_files": ["tasks.csv"]}, "CSV file(s)"),
        ],
    )
    def test_empty_is_refused_with_a_configured_specification(
        self, run, run_submit, monkeypatch, configured, named
    ):
        # Refused on the command line as parsed; from the configuration,
        # as the command starts, rather than its Task Groups submitted
        import dataclasses

        import yellowdog_cli.submit as yd_submit

        monkeypatch.setattr(
            yd_submit,
            "CONFIG_WR",
            dataclasses.replace(yd_submit.CONFIG_WR, **configured),
        )
        _, err, client = run_submit()
        client.work_client.add_work_requirement.assert_not_called()
        assert run.exit_code == ExitCode.FAILURE
        assert "'--empty' submits no Task Groups" in err
        assert named in err

    def test_quiet_json_is_only_the_json(self, run_submit):
        out, _, _ = run_submit(quiet=True)
        assert out["id"] == WR_ID_1

    def test_dry_run_is_the_processed_specification(self, run_submit):
        out, _, client = run_submit(dry_run=True)
        client.work_client.add_work_requirement.assert_not_called()
        assert out["namespace"] == "ns" and out["taskGroups"] == []


class TestProvision:
    @pytest.fixture()
    def run_provision(self, run, monkeypatch):
        import dataclasses

        import yellowdog_cli.provision as yd_provision

        monkeypatch.setattr(
            yd_provision,
            "CONFIG_WP",
            dataclasses.replace(
                lazy_value(yd_provision.CONFIG_WP),
                worker_pool_data_file=None,
                template_id="crt-id",
                name="wp-name",
                target_instance_count=1,
            ),
        )
        monkeypatch.setattr(
            yd_provision, "warn_of_undefined_worker_pool_variables", lambda: None
        )
        monkeypatch.setattr(yd_provision, "get_template_id", lambda **k: "crt-id")
        monkeypatch.setattr(yd_provision, "get_user_data_property", lambda *a: None)
        monkeypatch.setattr(yd_provision, "link_entity", lambda *a: "[link]")

        def _run(**values):
            client = MagicMock()
            client.worker_pool_client.provision_worker_pool.return_value = (
                SimpleNamespace(id=WP_ID, name="wp-name")
            )
            return run(
                yd_provision,
                client=client,
                **{
                    "target": None,
                    "worker_pool_file": None,
                    "worker_pool_file_positional": None,
                    "content_path": None,
                    "report": False,
                    **values,
                },
            )

        return _run

    def test_the_provisioned_worker_pool(self, run_provision):
        out, _, _ = run_provision()
        assert out == {
            "id": WP_ID,
            "name": "wp-name",
            "namespace": "ns",
            "type": "worker-pools",
        }

    def test_dry_run_is_the_processed_specification(self, run_provision):
        out, _, client = run_provision(dry_run=True)
        client.worker_pool_client.provision_worker_pool.assert_not_called()
        assert out["requirementTemplateUsage"]["requirementName"] == "wp-name"


class TestInstantiate:
    @pytest.fixture()
    def run_instantiate(self, run, monkeypatch):
        import dataclasses

        import yellowdog_cli.instantiate as yd_instantiate

        monkeypatch.setattr(
            yd_instantiate,
            "CONFIG_WP",
            dataclasses.replace(
                lazy_value(yd_instantiate.CONFIG_WP),
                worker_pool_data_file=None,
                compute_requirement_data_file=None,
                template_id="crt-id",
                name="cr-name",
                target_instance_count=1,
            ),
        )
        monkeypatch.setattr(
            yd_instantiate, "warn_of_undefined_worker_pool_variables", lambda: None
        )
        monkeypatch.setattr(yd_instantiate, "get_template_id", lambda **k: "crt-id")
        monkeypatch.setattr(yd_instantiate, "get_user_data_property", lambda *a: None)
        monkeypatch.setattr(yd_instantiate, "link_entity", lambda *a: "[link]")

        def _run(**values):
            client = MagicMock()
            client.compute_client.provision_compute_requirement_template.side_effect = (
                lambda usage: SimpleNamespace(id=CR_ID, name=usage.requirementName)
            )
            return run(
                yd_instantiate,
                client=client,
                **{
                    "target": None,
                    "worker_pool_file": None,
                    "compute_requirement": None,
                    "compute_requirement_file_positional": None,
                    "content_path": None,
                    "report": False,
                    **values,
                },
            )

        return _run

    def test_the_instantiated_compute_requirement(self, run_instantiate):
        out, _, _ = run_instantiate()
        assert out == {
            "id": CR_ID,
            "name": "cr-name",
            "namespace": "ns",
            "type": "compute-requirements",
        }

    def test_dry_run_is_the_processed_specification(self, run_instantiate):
        out, _, client = run_instantiate(dry_run=True)
        client.compute_client.provision_compute_requirement_template.assert_not_called()
        assert out["requirementName"] == "cr-name"

    def test_batches_are_an_array(self, run_instantiate, monkeypatch):
        import dataclasses

        import yellowdog_cli.instantiate as yd_instantiate

        monkeypatch.setattr(
            yd_instantiate,
            "CONFIG_WP",
            dataclasses.replace(
                lazy_value(yd_instantiate.CONFIG_WP),
                compute_requirement_batch_size=1,
                target_instance_count=2,
            ),
        )
        out, _, _ = run_instantiate()
        assert [cr["type"] for cr in out] == ["compute-requirements"] * 2
        assert out[0]["name"] != out[1]["name"]
        reset_results()
        dry, _, _ = run_instantiate(dry_run=True)
        assert [cr["targetInstanceCount"] for cr in dry] == [1, 1]


class TestConfiguredWorkerPoolToken:
    def test_the_token_is_recorded(self, run_create):
        from datetime import datetime, timezone

        client = MagicMock()
        client.worker_pool_client.add_configured_worker_pool.return_value = (
            SimpleNamespace(
                workerPool=SimpleNamespace(id=WP_ID),
                token=SimpleNamespace(
                    secret="tok",
                    expiryTime=datetime(2026, 10, 1, 12, 0, tzinfo=timezone.utc),
                ),
            )
        )
        import yellowdog_cli.utils.resource_creation as yd_create

        # The request's construction is not what is under test
        with pytest.MonkeyPatch.context() as mp:
            mp.setattr(yd_create, "_get_model_object", lambda *a, **k: MagicMock())
            out, _, _ = run_create(
                [{"resource": "ConfiguredWorkerPool", "name": "cwp", "namespace": "n"}],
                client=client,
            )
        assert out == [
            _resource(
                "ConfiguredWorkerPool",
                "n/cwp",
                WP_ID,
                "created",
                token="tok",
                expiryTime="2026-10-01T12:00:00+00:00",
            )
        ]


# ---------------------------------------------------------------------------
# '--json' refused with the options that write their own output to stdout
# ---------------------------------------------------------------------------


class TestJsonExcludesStreaming:
    @pytest.mark.parametrize(
        "command, option",
        [
            ("yd-submit", "--progress"),
            ("yd-instantiate", "--report"),
        ],
    )
    def test_refused(self, command, option, capsys):
        from yellowdog_cli.utils.args import CLIParser

        with pytest.raises(SystemExit) as exit_info:
            CLIParser(command=command, argv=["--json", option])
        assert exit_info.value.code == 2
        assert f"--json cannot be combined with {option}" in capsys.readouterr().err

    @pytest.mark.parametrize("command", ["yd-submit", "yd-provision", "yd-instantiate"])
    def test_follow_alone_is_allowed(self, command):
        from yellowdog_cli.utils.args import CLIParser

        parser = CLIParser(command=command, argv=["--json", "--follow"])
        assert parser.json_output and parser.follow

    def test_each_option_alone_is_allowed(self):
        from yellowdog_cli.utils.args import CLIParser

        assert CLIParser(command="yd-submit", argv=["--progress"]).progress


# ===========================================================================
# The remaining commands: waiting, following, the data client, comparison,
# node actions and the two standalone utilities
# ===========================================================================

import sys as _sys  # noqa: E402
from pathlib import Path as _Path  # noqa: E402

import yellowdog_cli.compare as yd_compare  # noqa: E402
import yellowdog_cli.copy as yd_copy  # noqa: E402
import yellowdog_cli.delete as yd_delete  # noqa: E402
import yellowdog_cli.download as yd_download  # noqa: E402
import yellowdog_cli.follow as yd_follow  # noqa: E402
import yellowdog_cli.help as yd_help  # noqa: E402
import yellowdog_cli.ls as yd_ls  # noqa: E402
import yellowdog_cli.nodeaction as yd_nodeaction  # noqa: E402
import yellowdog_cli.upload as yd_upload  # noqa: E402
import yellowdog_cli.utils.dataclient.rclone as rclone_utils_module  # noqa: E402
import yellowdog_cli.utils.dataclient.wrapper as dcw_module  # noqa: E402
import yellowdog_cli.version as yd_version  # noqa: E402
import yellowdog_cli.wait as yd_wait  # noqa: E402
from yellowdog_cli.utils.config_types import ConfigDataClient  # noqa: E402
from yellowdog_cli.utils.dataclient.rclone_version import find_rclone  # noqa: E402
from yellowdog_cli.utils.results import rows_as_objects  # noqa: E402


class TestRowsAsObjects:
    def test_headings_become_lower_camel_case_keys(self):
        assert rows_as_objects(
            ["Node ID", "Status", "Worker Pool Match?", "Task Group Run Specification"],
            [["n1", "EMPTY", "YES", "spec"]],
        ) == [
            {
                "nodeId": "n1",
                "status": "EMPTY",
                "workerPoolMatch": "YES",
                "taskGroupRunSpecification": "spec",
            }
        ]

    def test_an_unheaded_column_is_dropped(self):
        # yd-compare's summary table numbers its rows in an unheaded column
        assert rows_as_objects(["", "Status"], [[1, "RUNNING"]]) == [
            {"status": "RUNNING"}
        ]


# ---------------------------------------------------------------------------
# yd-wait
# ---------------------------------------------------------------------------


class TestWait:
    def _client(self, wr_status=WorkRequirementStatus.COMPLETED):
        client = MagicMock()
        client.work_client.get_work_requirement_by_id.return_value = SimpleNamespace(
            name="wr", status=wr_status
        )
        client.worker_pool_client.get_worker_pool_by_id.return_value = SimpleNamespace(
            name="wp", status=WorkerPoolStatus.TERMINATED
        )
        client.compute_client.get_compute_requirement_by_id.return_value = (
            SimpleNamespace(name="cr", status=ComputeRequirementStatus.TERMINATED)
        )
        return client

    def _follow(self, monkeypatch, codes=None):
        """
        Following stubbed: each ID's stream failed with its code in 'codes'.
        """
        codes = codes or {}
        monkeypatch.setattr(yd_wait, "follow_ids", lambda _ctx, ids, timeout=None: ids)
        monkeypatch.setattr(
            yd_wait, "follow_exit_code_of", lambda ydid: codes.get(ydid, 0)
        )

    def test_each_id_is_recorded_with_its_status(self, run, monkeypatch):
        self._follow(monkeypatch)
        out, _, _ = run(
            yd_wait,
            client=self._client(),
            timeout=None,
            yellowdog_ids=[WR_ID_1, WP_ID, CR_ID],
        )
        assert out == [
            {"id": WR_ID_1, "name": "wr", "status": "COMPLETED", "succeeded": True},
            {"id": WP_ID, "name": "wp", "status": "TERMINATED", "succeeded": True},
            {"id": CR_ID, "name": "cr", "status": "TERMINATED", "succeeded": True},
        ]
        assert run.exit_code == 0

    def test_nothing_left_to_wait_for_succeeds(self, run, monkeypatch):
        """
        Every match of a pattern has finished: nothing is followed or recorded.
        """
        monkeypatch.setattr(yd_wait, "resolve_targets", lambda *a, **k: [])

        def never(*a, **k):
            raise AssertionError("followed")

        monkeypatch.setattr(yd_wait, "follow_ids", never)
        out, _, _ = run(
            yd_wait, client=self._client(), timeout=None, yellowdog_ids=["run-*"]
        )
        assert out == []
        assert run.exit_code == 0

    def test_a_failed_work_requirement_did_not_succeed(self, run, monkeypatch):
        self._follow(monkeypatch)
        out, err, _ = run(
            yd_wait,
            client=self._client(WorkRequirementStatus.FAILED),
            timeout=None,
            yellowdog_ids=[WR_ID_1],
        )
        assert out == [
            {"id": WR_ID_1, "name": "wr", "status": "FAILED", "succeeded": False}
        ]
        assert "ended with status 'FAILED'" in err
        assert run.exit_code == 1

    def test_a_non_terminal_state_is_a_failure_not_a_success(self, run, monkeypatch):
        # Following ended (a timeout, a stream not followed) with the Work
        # Requirement still running: that must not exit 0
        self._follow(monkeypatch)
        out, err, _ = run(
            yd_wait,
            client=self._client(WorkRequirementStatus.RUNNING),
            timeout=None,
            yellowdog_ids=[WR_ID_1],
        )
        assert out == [
            {"id": WR_ID_1, "name": "wr", "status": "RUNNING", "succeeded": False}
        ]
        assert "is still RUNNING" in err
        assert run.exit_code == 1

    def test_a_non_terminal_state_takes_the_following_failures_code(
        self, run, monkeypatch
    ):
        # The stream was lost for good (8): that is why it is still running
        self._follow(monkeypatch, codes={WR_ID_1: 8})
        run(
            yd_wait,
            client=self._client(WorkRequirementStatus.RUNNING),
            timeout=None,
            yellowdog_ids=[WR_ID_1],
        )
        assert run.exit_code == 8

    def test_a_timeout_is_not_charged_with_another_ids_stream_failure(
        self, run, monkeypatch
    ):
        # WR_ID_1 is still running when the timeout ends following, its own
        # stream sound; WR_ID_2's stream failed because it does not exist.
        # Two causes, so 1, never WR_ID_2's 6 for both
        self._follow(monkeypatch, codes={WR_ID_2: 6})
        client = self._client(WorkRequirementStatus.RUNNING)
        response = Response()
        response.status_code = 404
        found = SimpleNamespace(name="wr", status=WorkRequirementStatus.RUNNING)

        def fetch(ydid):
            if ydid == WR_ID_2:
                raise HTTPError("404", response=response)
            return found

        client.work_client.get_work_requirement_by_id.side_effect = fetch
        run(yd_wait, client=client, timeout=10, yellowdog_ids=[WR_ID_1, WR_ID_2])
        assert run.exit_code == 1

    def test_an_unfetchable_status_is_null_with_its_exit_code(self, run, monkeypatch):
        self._follow(monkeypatch)
        client = self._client()
        response = Response()
        response.status_code = 404
        client.work_client.get_work_requirement_by_id.side_effect = HTTPError(
            "404", response=response
        )
        out, _, _ = run(yd_wait, client=client, timeout=None, yellowdog_ids=[WR_ID_1])
        assert out == [
            {"id": WR_ID_1, "name": None, "status": None, "succeeded": False}
        ]
        assert run.exit_code == 6

    def test_a_work_requirement_failure_with_another_failure_exits_1(
        self, run, monkeypatch
    ):
        self._follow(monkeypatch)
        client = self._client(WorkRequirementStatus.CANCELLED)
        response = Response()
        response.status_code = 404
        client.worker_pool_client.get_worker_pool_by_id.side_effect = HTTPError(
            "404", response=response
        )
        run(yd_wait, client=client, timeout=None, yellowdog_ids=[WR_ID_1, WP_ID])
        assert run.exit_code == 1

    @pytest.mark.parametrize(
        "argv",
        [[], ["not-an-id"], ["ydid:node:000000:aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa"]],
    )
    def test_no_id_or_one_that_cannot_be_waited_for_is_a_usage_error(self, argv):
        from yellowdog_cli.utils.args import CLIParser

        with pytest.raises(SystemExit) as raised:
            CLIParser(command="yd-wait", argv=argv)
        assert raised.value.code == 2

    def test_a_timeout(self):
        from yellowdog_cli.utils.args import CLIParser

        assert (
            CLIParser(command="yd-wait", argv=["--timeout", "60", WR_ID_1]).timeout
            == 60
        )


# ---------------------------------------------------------------------------
# yd-follow: '--json' streams the events
# ---------------------------------------------------------------------------


class TestFollow:
    def test_json_streams_the_events(self):
        from yellowdog_cli.utils.args import CLIParser

        parser = CLIParser(command="yd-follow", argv=["--json", WR_ID_1])
        assert parser.events_as_json and parser.json_output

    @pytest.mark.parametrize(
        "command, argv",
        [
            ("yd-follow", ["--raw-events", WR_ID_1]),
            ("yd-cancel", ["--follow", "--raw-events", "wr"]),
            ("yd-submit", ["--follow", "--raw-events"]),
        ],
    )
    def test_raw_events_is_not_an_option(self, command, argv, capsys):
        # The raw event stream is yd-follow's '--json'; '--raw-events' is not
        # an option, on yd-follow or on any command taking '--follow'
        from yellowdog_cli.utils.args import CLIParser

        with pytest.raises(SystemExit) as exit_info:
            CLIParser(command=command, argv=argv)
        assert exit_info.value.code == 2
        assert "--raw-events" in capsys.readouterr().err

    def test_json_is_refused_with_progress(self, capsys):
        from yellowdog_cli.utils.args import CLIParser

        with pytest.raises(SystemExit) as exit_info:
            CLIParser(command="yd-follow", argv=["--json", "--progress", WR_ID_1])
        assert exit_info.value.code == 2
        assert "--json cannot be combined with --progress" in capsys.readouterr().err

    def test_the_events_are_printed_raw_and_nothing_follows(self, monkeypatch, capsys):
        from yellowdog_cli.utils.args import CLIParser

        args = CLIParser(command="yd-follow", argv=["--json", "--nf", WR_ID_1])
        for target in (
            results_module,
            printing_module,
            event_printing_module,
            wrapper_module,
        ):
            # A command taking a context has none of its own
            if hasattr(target, "ARGS_PARSER"):
                monkeypatch.setattr(target, "ARGS_PARSER", args)
        output_settings.configure_output(args)
        monkeypatch.setattr(wrapper_module, "CLIENT", MagicMock())
        event = {"name": "wr", "status": "RUNNING", "taskGroups": []}

        def follow(_ctx, ids, auto_cr=False):
            event_printing_module.print_event(
                "data:" + __import__("json").dumps(event), YDIDType_WR
            )
            return ids

        monkeypatch.setattr(yd_follow, "follow_ids", follow)
        monkeypatch.setattr(yd_follow, "follow_exit_code", lambda: 0)
        with pytest.raises(SystemExit) as exit_info:
            yd_follow.main()
        assert exit_info.value.code == 0
        # The event itself, and no result array after it
        assert json_loads(capsys.readouterr().out) == event

    def test_no_events_print_nothing_rather_than_an_empty_array(
        self, monkeypatch, capsys
    ):
        from yellowdog_cli.utils.args import CLIParser

        args = CLIParser(command="yd-follow", argv=["--json", "--nf", WR_ID_1])
        for target in (results_module, printing_module, wrapper_module):
            # A command taking a context has none of its own
            if hasattr(target, "ARGS_PARSER"):
                monkeypatch.setattr(target, "ARGS_PARSER", args)
        output_settings.configure_output(args)
        monkeypatch.setattr(wrapper_module, "CLIENT", MagicMock())
        monkeypatch.setattr(
            yd_follow, "follow_ids", lambda _ctx, ids, auto_cr=False: ids
        )
        monkeypatch.setattr(yd_follow, "follow_exit_code", lambda: 0)
        with pytest.raises(SystemExit):
            yd_follow.main()
        assert capsys.readouterr().out == ""

    def test_nothing_left_to_follow_succeeds(self, monkeypatch):
        """
        Every match of a pattern has finished: nothing is followed.
        """
        from yellowdog_cli.utils.args import CLIParser

        args = CLIParser(command="yd-follow", argv=["--nf", WR_ID_1])
        monkeypatch.setattr(wrapper_module, "ARGS_PARSER", args)
        output_settings.configure_output(args)
        monkeypatch.setattr(wrapper_module, "CLIENT", MagicMock())
        monkeypatch.setattr(yd_follow, "resolve_targets", lambda *a, **k: [])

        def never(*a, **k):
            raise AssertionError("followed")

        monkeypatch.setattr(yd_follow, "follow_ids", never)
        with pytest.raises(SystemExit) as exit_info:
            yd_follow.main()
        assert exit_info.value.code == 0

    @pytest.mark.parametrize("given", [False, True])
    def test_compute_requirements_follows_each_pools_in_its_place(
        self, monkeypatch, given
    ):
        from yellowdog_cli.utils.args import CLIParser

        pool = "ydid:wrkrpool:000000:aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa"
        compute = "ydid:compreq:000000:aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa"
        argv = ["--nf", *(["--compute-requirements"] if given else []), pool]
        args = CLIParser(command="yd-follow", argv=argv)
        monkeypatch.setattr(wrapper_module, "ARGS_PARSER", args)
        output_settings.configure_output(args)
        monkeypatch.setattr(wrapper_module, "CLIENT", MagicMock())
        monkeypatch.setattr(
            yd_follow,
            "compute_requirements_of_worker_pools",
            lambda _ctx, ids: [compute for _ in ids],
        )
        followed: list[list[str]] = []
        monkeypatch.setattr(
            yd_follow,
            "follow_ids",
            lambda _ctx, ids, auto_cr=False: followed.append(ids) or ids,
        )
        monkeypatch.setattr(yd_follow, "follow_exit_code", lambda: 0)
        with pytest.raises(SystemExit) as exit_info:
            yd_follow.main()
        assert exit_info.value.code == 0
        assert followed == [[compute] if given else [pool]]

    def test_only_yd_follow_streams_events_as_json(self):
        from yellowdog_cli.utils.args import CLIParser

        assert not CLIParser(command="yd-follow", argv=[WR_ID_1]).events_as_json
        # Another command's '--follow --json' still follows through status
        # messages, which '--json' silences: its document is the result
        assert not CLIParser(
            command="yd-cancel", argv=["--json", "--follow", "-D"]
        ).events_as_json


from yellowdog_cli.utils.ydid_utils import YDIDType as _YDIDType  # noqa: E402

YDIDType_WR = _YDIDType.WORK_REQUIREMENT


# ---------------------------------------------------------------------------
# The data client, against a local rclone backend
# ---------------------------------------------------------------------------

needs_rclone = pytest.mark.skipif(
    find_rclone() is None, reason="needs an rclone binary"
)

_DC_DEFAULTS = {
    **_DEFAULTS,
    "upgrade_rclone": False,
    "which_rclone": False,
    "sync": False,
    "recursive": False,
    "flatten": False,
    "long_listing": False,
    "destination": None,
    "into": None,
    "remote_paths": [],
}


@pytest.fixture()
def remote(tmp_path, monkeypatch):
    """
    A local rclone 'remote' under tmp_path: 'remote/a.txt' (5 bytes) and
    'remote/sub/b.txt' (3 bytes), with the working directory at tmp_path
    so that the remote's relative bucket resolves there.
    """
    monkeypatch.chdir(tmp_path)
    (tmp_path / "remote" / "sub").mkdir(parents=True)
    (tmp_path / "remote" / "a.txt").write_text("hello")
    (tmp_path / "remote" / "sub" / "b.txt").write_text("abc")
    return tmp_path


@pytest.fixture()
def run_dc(monkeypatch, capsys):
    """
    Return run_dc(module, **args): run a data client command's main()
    through dataclient_wrapper against the local 'remote', and return
    (parsed stdout, stderr, exit code); stdout is left as text when
    'json_output' is false, and is None for a usage or configuration exit,
    which prints nothing on it.
    """
    config = ConfigDataClient(remote="loc,type=local", bucket="remote")

    def _run(module, **values):
        args = MagicMock(**{**_DC_DEFAULTS, **values})
        for target in (
            module,
            results_module,
            printing_module,
            interactive_module,
            dcw_module,
            rclone_utils_module,
        ):
            # A command taking a context has none of its own
            if hasattr(target, "ARGS_PARSER"):
                monkeypatch.setattr(target, "ARGS_PARSER", args)
        output_settings.configure_output(args)
        for name in ("CONFIG_DATA_CLIENT", "CONFIG_SRC", "CONFIG_DST"):
            if hasattr(module, name):
                monkeypatch.setattr(module, name, config)
        with pytest.raises(SystemExit) as exit_info:
            module.main()
        out, err = capsys.readouterr()
        code = exit_info.value.code
        if args.json_output and code in (ExitCode.USAGE, ExitCode.CONFIGURATION):
            # A usage or configuration error leaves stdout empty
            # (docs/json-output.md), a refusal as the command starts included
            assert out == ""
            return None, err, code
        return (json_loads(out) if args.json_output else out), err, code

    return _run


def _comparable(entries: list[dict]) -> list[dict]:
    """
    The entries without what varies by run and by backend: the modification
    time, and a directory's size (-1 on object stores, the inode's on local).
    """
    return [
        {
            k: v
            for k, v in e.items()
            if k in ("Path", "Name", "IsDir", "Listing")
            or (k == "Size" and not e["IsDir"])
        }
        for e in entries
    ]


@needs_rclone
class TestLs:
    def test_the_lsjson_entries(self, remote, run_dc):
        out, _, code = run_dc(yd_ls, remote_paths=["loc:remote"])
        assert code == 0
        # Exactly the spec's keys, as rclone spells them, and the path the
        # entry was listed under
        assert all(
            set(e) == {"Path", "Name", "Size", "ModTime", "IsDir", "Listing"}
            for e in out
        )
        assert sorted(_comparable(out), key=lambda e: e["Path"]) == [
            {
                "Path": "a.txt",
                "Name": "a.txt",
                "Size": 5,
                "IsDir": False,
                "Listing": "loc:remote",
            },
            {"Path": "sub", "Name": "sub", "IsDir": True, "Listing": "loc:remote"},
        ]

    def test_entries_from_several_paths_name_their_listing(self, remote, run_dc):
        out, _, code = run_dc(yd_ls, remote_paths=["loc:remote", "loc:remote/sub"])
        assert code == 0
        assert sorted((e["Listing"], e["Path"]) for e in out) == [
            ("loc:remote", "a.txt"),
            ("loc:remote", "sub"),
            ("loc:remote/sub", "b.txt"),
        ]

    @pytest.mark.parametrize("json_output", [True, False])
    def test_a_missing_path_fails_and_the_rest_are_listed(
        self, remote, run_dc, json_output
    ):
        out, err, code = run_dc(
            yd_ls,
            remote_paths=["loc:remote/nope", "loc:remote/sub"],
            json_output=json_output,
        )
        assert code == 1
        text = " ".join(err.split())
        assert "'loc:remote/nope' does not exist" in text
        assert "1 path could not be listed" in text
        if json_output:
            assert [e["Path"] for e in out] == ["b.txt"]
        else:
            assert "b.txt" in out

    @pytest.mark.parametrize("json_output", [True, False])
    def test_an_empty_directory_is_an_empty_listing(self, remote, run_dc, json_output):
        (remote / "remote" / "empty").mkdir()
        out, _, code = run_dc(
            yd_ls, remote_paths=["loc:remote/empty"], json_output=json_output
        )
        assert code == 0
        assert out == [] if json_output else "(empty)" in out

    def test_a_wildcard_matching_nothing_is_an_empty_listing(self, remote, run_dc):
        out, _, code = run_dc(yd_ls, remote_paths=["loc:remote/zz*"])
        assert out == [] and code == 0

    def test_a_wildcard_in_a_missing_directory_fails(self, remote, run_dc):
        _, err, code = run_dc(yd_ls, remote_paths=["loc:nosuch/*"])
        assert code == 1
        assert "does not exist" in " ".join(err.split())

    def test_a_file_named_by_its_path_is_listed(self, remote, run_dc):
        out, _, code = run_dc(
            yd_ls, remote_paths=["loc:remote/a.txt"], json_output=False
        )
        assert code == 0
        assert "a.txt" in out

    def test_a_repeated_path_is_listed_once(self, remote, run_dc):
        out, _, _ = run_dc(yd_ls, remote_paths=["loc:remote/sub", "loc:remote/sub"])
        assert [e["Path"] for e in out] == ["b.txt"]

    def test_long_with_json_is_refused_as_parsed(self, capsys):
        from yellowdog_cli.utils.args import CLIParser

        with pytest.raises(SystemExit) as raised:
            CLIParser(command="yd-ls", argv=["--long", "--json"])
        assert raised.value.code == 2
        assert "--long cannot be used with --json" in capsys.readouterr().err

    def test_recursive(self, remote, run_dc):
        out, _, _ = run_dc(yd_ls, remote_paths=["loc:remote"], recursive=True)
        assert sorted(e["Path"] for e in out) == ["a.txt", "sub", "sub/b.txt"]

    def test_a_glob(self, remote, run_dc):
        out, _, _ = run_dc(yd_ls, remote_paths=["loc:remote/*.txt"])
        assert [e["Name"] for e in out] == ["a.txt"]

    def test_a_glob_recursive_includes_a_matched_directorys_contents(
        self, remote, run_dc
    ):
        out, _, _ = run_dc(yd_ls, remote_paths=["loc:remote/s*"], recursive=True)
        assert sorted(e["Path"] for e in out) == ["sub", "sub/b.txt"]

    def test_the_default_listing_is_not_printed(self, remote, run_dc):
        # stdout is the document alone: run_dc would fail to parse a table
        out, _, _ = run_dc(yd_ls, remote_paths=["loc:remote"], long_listing=True)
        assert isinstance(out, list)

    def test_an_empty_listing_is_an_empty_array(self, remote, run_dc):
        (remote / "remote" / "empty").mkdir()
        out, _, _ = run_dc(yd_ls, remote_paths=["loc:remote/empty"])
        assert out == []


@needs_rclone
class TestMissingPathWarnings:
    """
    A missing remote path is reported by the command's own message, never by
    rclone_api's UserWarning, which also spells out the whole rclone command
    line, an inline remote's parameters included.
    """

    @pytest.mark.parametrize(
        "module, values",
        [
            ("ls", {"remote_paths": ["loc:remote/nosuch"]}),
            ("ls", {"remote_paths": ["loc:remote/nosuch"], "json_output": False}),
            ("ls", {"remote_paths": ["loc:nosuch/*"]}),
            ("download", {"remote_paths": ["loc:remote/nope"]}),
            ("download", {"remote_paths": ["loc:remote/nope"], "dry_run": True}),
            ("download", {"remote_paths": ["loc:nosuch/*"], "dry_run": True}),
            ("delete", {"remote_paths": ["loc:remote/nosuch"]}),
            ("delete", {"remote_paths": ["loc:remote/nosuch"], "json_output": False}),
            ("copy", {"src_path": "loc:remote/nosuch", "dst_path": "loc:dst"}),
        ],
    )
    def test_no_library_warning(self, remote, run_dc, module, values):
        modules = {"ls": yd_ls, "download": yd_download, "delete": yd_delete}
        modules["copy"] = yd_copy
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always")
            _, err, _ = run_dc(modules[module], **values)
        assert [str(w.message) for w in caught] == []
        assert "UserWarning" not in err


@needs_rclone
class TestUpload:
    def test_a_file(self, remote, run_dc):
        (remote / "up.txt").write_text("1234")
        out, _, code = run_dc(yd_upload, local_paths=["up.txt"])
        assert code == 0
        assert out == [
            {
                "source": "up.txt",
                "destination": "loc:remote/up.txt",
                "size": 4,
                "action": "uploaded",
            }
        ]
        assert (remote / "remote" / "up.txt").read_text() == "1234"

    def test_a_directory_records_each_file(self, remote, run_dc):
        (remote / "d" / "e").mkdir(parents=True)
        (remote / "d" / "x.txt").write_text("x")
        (remote / "d" / "e" / "y.txt").write_text("yy")
        out, _, _ = run_dc(yd_upload, local_paths=["d"], recursive=True)
        assert sorted(out, key=lambda r: r["source"]) == [
            {
                "source": str(_Path("d") / "e" / "y.txt"),
                "destination": "loc:remote/d/e/y.txt",
                "size": 2,
                "action": "uploaded",
            },
            {
                "source": str(_Path("d") / "x.txt"),
                "destination": "loc:remote/d/x.txt",
                "size": 1,
                "action": "uploaded",
            },
        ]
        assert (remote / "remote" / "d" / "e" / "y.txt").exists()

    def test_dry_run(self, remote, run_dc):
        (remote / "up.txt").write_text("1234")
        out, _, _ = run_dc(yd_upload, local_paths=["up.txt"], dry_run=True)
        assert [r["action"] for r in out] == ["would upload"]
        assert not (remote / "remote" / "up.txt").exists()

    def test_a_missing_path_failed(self, remote, run_dc):
        out, _, _ = run_dc(yd_upload, local_paths=["nope.txt"])
        assert out == [
            {
                "source": "nope.txt",
                "destination": None,
                "size": None,
                "action": "failed",
                "error": "Path does not exist: 'nope.txt'",
            }
        ]

    def test_a_directory_without_recursive_fails(self, remote, run_dc):
        # As 'cp' without '-r' does: almost always a mistake
        (remote / "d").mkdir()
        out, _, code = run_dc(yd_upload, local_paths=["d"])
        assert [(r["source"], r["action"]) for r in out] == [("d", "failed")]
        assert code == 1

    def test_a_failure_does_not_stop_the_rest(self, remote, run_dc, monkeypatch):
        import yellowdog_cli.utils.dataclient.operations as dcu

        (remote / "one.txt").write_text("1")
        (remote / "two.txt").write_text("2")
        real_copy_files = dcu._copy_files

        def copy_files(rclone, src_dir, dst_dir, names):
            # One rclone run for both, failing having copied 'two.txt' alone:
            # which arrived is read back from the remote
            real_copy_files(
                rclone, src_dir, dst_dir, [n for n in names if n != "one.txt"]
            )
            return SimpleNamespace(returncode=1, stderr="refused")

        monkeypatch.setattr(dcu, "_copy_files", copy_files)
        out, err, code = run_dc(yd_upload, local_paths=["one.txt", "two.txt"])
        assert [(r["source"], r["action"]) for r in out] == [
            ("one.txt", "failed"),
            ("two.txt", "uploaded"),
        ]
        assert code == 1
        assert "1 item failed to upload" in " ".join(err.split())
        assert (remote / "remote" / "two.txt").exists()

    def test_several_directories_to_one_destination_keep_their_names(
        self, remote, run_dc
    ):
        for name in ("a", "b"):
            (remote / name).mkdir()
            (remote / name / f"{name}.txt").write_text(name)
        _, _, code = run_dc(
            yd_upload, local_paths=["a", "b"], destination="out", recursive=True
        )
        assert code == 0
        assert (remote / "remote" / "out" / "a" / "a.txt").exists()
        assert (remote / "remote" / "out" / "b" / "b.txt").exists()

    def test_colliding_destinations_upload_nothing(self, remote, run_dc):
        # Two directories of one name would merge, and under --sync the
        # second would delete what the first uploaded
        for parent in ("x", "y"):
            (remote / parent / "data").mkdir(parents=True)
            (remote / parent / "data" / f"{parent}.txt").write_text(parent)
        _, err, code = run_dc(
            yd_upload, local_paths=["x/data", "y/data"], sync=True, recursive=True
        )
        assert code == 2
        assert "would both be uploaded to 'loc:remote/data'" in " ".join(err.split())
        assert not (remote / "remote" / "data").exists()

    @pytest.mark.parametrize("names, code", [(("same", "same"), 2), (("x", "y"), 0)])
    def test_flattened_directories_collide_only_on_a_file(
        self, remote, run_dc, names, code
    ):
        # Flattened, two directories of one name land in one remote directory,
        # which is refused only where a file would land on another's path
        for parent, name in zip(("p", "q"), names):
            (remote / parent / "data").mkdir(parents=True)
            (remote / parent / "data" / f"{name}.txt").write_text(name)
        _, _, exit_code = run_dc(
            yd_upload,
            local_paths=["p/data", "q/data"],
            flatten=True,
            json_output=False,
        )
        assert exit_code == code

    def test_a_sync_dry_run_reports_what_it_would_delete(self, remote, run_dc):
        # Into a directory within the bucket: a sync into the bucket itself
        # is refused
        (remote / "d").mkdir()
        (remote / "d" / "c.txt").write_text("hello")
        out, _, code = run_dc(
            yd_upload,
            local_paths=["d"],
            destination="loc:remote/sub",
            sync=True,
            dry_run=True,
        )
        assert code == 0
        deletions = [r["destination"] for r in out if r["action"] == "would delete"]
        assert deletions == ["loc:remote/sub/b.txt"]
        assert (remote / "remote" / "sub" / "b.txt").exists()

    def test_a_symbolic_link_is_not_recorded_as_uploaded(self, remote, run_dc):
        (remote / "d").mkdir()
        (remote / "d" / "real.txt").write_text("r")
        (remote / "d" / "link.txt").symlink_to(remote / "d" / "real.txt")
        out, err, _ = run_dc(yd_upload, local_paths=["d"], recursive=True)
        assert [r["destination"] for r in out] == ["loc:remote/d/real.txt"]
        assert "1 symbolic link" in " ".join(err.split())

    def test_an_empty_flattened_directory_is_recorded(self, remote, run_dc):
        (remote / "empty").mkdir()
        out, _, code = run_dc(yd_upload, local_paths=["empty"], flatten=True)
        assert [(r["source"], r["action"]) for r in out] == [("empty", "skipped")]
        assert code == 0

    @pytest.mark.parametrize(
        "argv, message",
        [
            ([], "the following arguments are required: <local-path>"),
            (["--sync", "--flatten", "x"], "--sync cannot be used with --flatten"),
        ],
    )
    def test_refused_as_parsed(self, argv, message, capsys):
        from yellowdog_cli.utils.args import CLIParser

        with pytest.raises(SystemExit) as raised:
            CLIParser(command="yd-upload", argv=argv)
        assert raised.value.code == 2
        assert message in capsys.readouterr().err

    @pytest.mark.parametrize("command", ["yd-upload", "yd-download"])
    def test_which_rclone_needs_no_paths(self, command):
        from yellowdog_cli.utils.args import CLIParser

        CLIParser(command=command, argv=["--which-rclone"])


@needs_rclone
class TestDownload:
    def test_a_file(self, remote, run_dc):
        out, _, code = run_dc(
            yd_download, remote_paths=["loc:remote/a.txt"], into="got"
        )
        assert code == 0
        # '--into' gives the file its own path, which it occupies itself
        assert out == [
            {
                "source": "loc:remote/a.txt",
                "destination": str(_Path("got") / "a.txt"),
                "size": 5,
                "action": "downloaded",
                "match": "loc:remote/a.txt",
            }
        ]
        assert (remote / "got" / "a.txt").read_text() == "hello"

    def test_on_windows_an_item_no_file_can_be_named_fails_alone(
        self, remote, run_dc, monkeypatch
    ):
        # download.py's own platform alone, so rclone is still found as here
        monkeypatch.setattr(yd_download, "sys", SimpleNamespace(platform="win32"))
        out, _, code = run_dc(
            yd_download,
            remote_paths=["loc:remote/x:y.txt", "loc:remote/a.txt"],
            into="got",
        )
        assert code == 1
        assert [(r["source"], r["action"]) for r in out] == [
            ("loc:remote/x:y.txt", "failed"),
            ("loc:remote/a.txt", "downloaded"),
        ]
        assert "cannot be a file name on Windows" in out[0]["error"]
        assert (remote / "got" / "a.txt").read_text() == "hello"

    def test_a_file_dry_run_names_the_same_destination(self, remote, run_dc):
        out, _, _ = run_dc(
            yd_download, remote_paths=["loc:remote/a.txt"], into="got", dry_run=True
        )
        assert [(r["destination"], r["action"]) for r in out] == [
            (str(_Path("got") / "a.txt"), "would download")
        ]
        assert not (remote / "got").exists()

    def test_a_directory_records_each_file(self, remote, run_dc):
        out, _, _ = run_dc(yd_download, remote_paths=["loc:remote/sub"])
        assert out == [
            {
                "source": "loc:remote/sub/b.txt",
                "destination": str(_Path("sub") / "b.txt"),
                "size": 3,
                "action": "downloaded",
                "match": "loc:remote/sub",
            }
        ]
        assert (remote / "sub" / "b.txt").read_text() == "abc"

    def test_a_glob(self, remote, run_dc):
        out, _, _ = run_dc(yd_download, remote_paths=["loc:remote/*"], into="got")
        assert sorted((r["source"], r["destination"]) for r in out) == [
            ("loc:remote/a.txt", str(_Path("got") / "a.txt")),
            ("loc:remote/sub/b.txt", str(_Path("got") / "sub" / "b.txt")),
        ]

    def test_dry_run_records_each_file_and_downloads_nothing(self, remote, run_dc):
        out, _, _ = run_dc(yd_download, remote_paths=["loc:remote/*"], dry_run=True)
        assert sorted(out, key=lambda r: r["source"]) == [
            {
                "source": "loc:remote/a.txt",
                "destination": "a.txt",
                "size": 5,
                "action": "would download",
                "match": "loc:remote/a.txt",
            },
            {
                "source": "loc:remote/sub/b.txt",
                "destination": str(_Path("sub") / "b.txt"),
                "size": 3,
                "action": "would download",
                "match": "loc:remote/sub",
            },
        ]
        assert not (remote / "a.txt").exists()

    def test_the_dry_run_records_group_into_commanders_selection(self, remote, run_dc):
        # Commander offers the top-level items the records name in 'match'
        qt_guard.require_qt()
        from yellowdog_cli.commander.selection import (
            ObjectSummary,
            parse_download_summaries,
        )

        out, _, _ = run_dc(yd_download, remote_paths=["loc:remote/*"], dry_run=True)
        assert sorted(parse_download_summaries(out), key=lambda o: o.path) == [
            ObjectSummary(path="loc:remote/a.txt", name="a.txt", is_dir=False),
            ObjectSummary(path="loc:remote/sub", name="sub/", is_dir=True),
        ]

    @pytest.mark.parametrize("path", ["loc:remote/sub", "loc:remote/s*"])
    @pytest.mark.parametrize("dry_run", [False, True])
    def test_flattened_records_name_the_flat_destinations(
        self, remote, run_dc, path, dry_run
    ):
        (remote / "remote" / "sub" / "deeper").mkdir()
        (remote / "remote" / "sub" / "deeper" / "c.txt").write_text("xyz")
        out, _, code = run_dc(
            yd_download,
            remote_paths=[path],
            destination="flat",
            flatten=True,
            dry_run=dry_run,
        )
        assert code == 0
        action = "would download" if dry_run else "downloaded"
        assert sorted((r["source"], r["destination"], r["action"]) for r in out) == [
            ("loc:remote/sub/b.txt", str(_Path("flat") / "b.txt"), action),
            ("loc:remote/sub/deeper/c.txt", str(_Path("flat") / "c.txt"), action),
        ]
        assert all(r["match"] == "loc:remote/sub" for r in out)
        assert (remote / "flat" / "c.txt").exists() != dry_run

    def test_a_missing_path_fails(self, remote, run_dc):
        # Nothing downloaded is not a success: a script fetching results
        # must not read it as one
        out, _, code = run_dc(yd_download, remote_paths=["loc:remote/nope"])
        assert [(r["source"], r["action"]) for r in out] == [
            ("loc:remote/nope", "failed")
        ]
        assert "does not exist" in out[0]["error"]
        assert code == 1

    def test_a_wildcard_matching_nothing_fails(self, remote, run_dc):
        out, _, code = run_dc(yd_download, remote_paths=["loc:remote/zz*"])
        assert out[0]["error"] == "No matches for wildcard 'loc:remote/zz*'"
        assert code == 1

    def test_an_empty_directory_downloads_nothing_successfully(self, remote, run_dc):
        (remote / "remote" / "empty").mkdir()
        out, _, code = run_dc(yd_download, remote_paths=["loc:remote/empty"])
        assert out == [] and code == 0

    def test_a_failure_does_not_stop_the_rest(self, remote, run_dc):
        out, err, code = run_dc(
            yd_download, remote_paths=["loc:remote/nope", "loc:remote/a.txt"]
        )
        assert [(r["source"], r["action"]) for r in out] == [
            ("loc:remote/nope", "failed"),
            ("loc:remote/a.txt", "downloaded"),
        ]
        assert code == 1
        assert "1 item failed to download" in " ".join(err.split())
        assert (remote / "a.txt").exists()

    def test_a_mid_path_wildcard_fails_only_its_argument(self, remote, run_dc):
        out, _, code = run_dc(
            yd_download, remote_paths=["loc:re*/a.txt", "loc:remote/a.txt"]
        )
        assert [r["action"] for r in out] == ["failed", "downloaded"]
        assert code == 1

    def test_syncs_into_one_destination_download_nothing(self, remote, run_dc):
        _, err, code = run_dc(
            yd_download,
            remote_paths=["loc:remote/sub", "loc:remote"],
            destination="out",
            sync=True,
        )
        assert code == 2
        assert "would both be synced to 'out'" in " ".join(err.split())
        assert not (remote / "out").exists()

    def test_a_wildcard_the_check_cannot_list_is_failed_not_synced(
        self, remote, run_dc, monkeypatch
    ):
        # The check's listing fails though the download's would succeed, as
        # a transient failure might: the wildcard is never synced unchecked,
        # and the other argument still is
        def unlisted(config, remote_path, allow_empty=False):
            raise RuntimeError("Cannot access 'loc:remote': network blip")

        monkeypatch.setattr(yd_download, "config_glob_matches", unlisted)
        out, _, code = run_dc(
            yd_download,
            remote_paths=["loc:remote/su*", "loc:remote/a.txt"],
            destination="out",
            sync=True,
        )
        assert code == 1
        failed = [r for r in out if r["action"] == "failed"]
        assert [r["source"] for r in failed] == ["loc:remote/su*"]
        assert "could not be checked for a safe --sync" in failed[0]["error"]
        assert "network blip" in failed[0]["error"]
        assert not (remote / "out" / "sub").exists()
        assert (remote / "out" / "a.txt").exists()

    def test_a_wildcard_matching_nothing_still_fails_as_such(self, remote, run_dc):
        out, _, code = run_dc(
            yd_download, remote_paths=["loc:remote/zz*"], destination="out", sync=True
        )
        assert code == 1
        assert [r["action"] for r in out] == ["failed"]
        assert "No matches" in out[0]["error"]

    def test_a_sync_into_the_current_directory_is_refused(self, remote, run_dc):
        _, err, code = run_dc(yd_download, remote_paths=["/"], sync=True)
        assert code == 2
        assert "name it with '-d .'" in " ".join(err.split())

    def test_a_sync_into_the_current_directory_named_explicitly_runs(
        self, remote, run_dc
    ):
        # A dry run, so the test's own directory is left as it is
        _, _, code = run_dc(
            yd_download,
            remote_paths=["loc:remote/sub"],
            sync=True,
            destination=".",
            dry_run=True,
        )
        assert code == 0

    def test_without_sync_one_destination_still_merges(self, remote, run_dc):
        (remote / "remote" / "other").mkdir()
        (remote / "remote" / "other" / "c.txt").write_text("c")
        _, _, code = run_dc(
            yd_download,
            remote_paths=["loc:remote/sub", "loc:remote/other"],
            destination="out",
        )
        assert code == 0
        assert (remote / "out" / "b.txt").exists()
        assert (remote / "out" / "c.txt").exists()

    def test_a_sync_dry_run_reports_what_it_would_delete(self, remote, run_dc):
        (remote / "out").mkdir()
        (remote / "out" / "b.txt").write_text("kept")
        (remote / "out" / "stale.txt").write_text("gone")
        out, _, code = run_dc(
            yd_download,
            remote_paths=["loc:remote/sub"],
            destination="out",
            sync=True,
            dry_run=True,
        )
        assert code == 0
        deletions = [r["destination"] for r in out if r["action"] == "would delete"]
        assert deletions == [str(_Path("out") / "stale.txt")]
        assert (remote / "out" / "stale.txt").exists()

    def test_sync_with_flatten_is_refused_as_parsed(self, capsys):
        from yellowdog_cli.utils.args import CLIParser

        with pytest.raises(SystemExit) as raised:
            CLIParser(command="yd-download", argv=["--sync", "--flatten", "x"])
        assert raised.value.code == 2
        assert "--sync cannot be used with --flatten" in capsys.readouterr().err


@needs_rclone
class TestCopy:
    def test_a_directory_records_each_file(self, remote, run_dc):
        out, _, code = run_dc(
            yd_copy, src_path="loc:remote/sub", dst_path="loc:dst", recursive=True
        )
        assert code == 0
        assert out == [
            {
                "source": "loc:remote/sub/b.txt",
                "destination": "loc:dst/b.txt",
                "size": 3,
                "action": "copied",
            }
        ]
        assert (remote / "dst" / "b.txt").read_text() == "abc"

    def test_a_file(self, remote, run_dc):
        out, _, _ = run_dc(yd_copy, src_path="loc:remote/a.txt", dst_path="loc:c.txt")
        assert out == [
            {
                "source": "loc:remote/a.txt",
                "destination": "loc:c.txt",
                "size": 5,
                "action": "copied",
            }
        ]

    def test_dry_run(self, remote, run_dc):
        out, _, _ = run_dc(
            yd_copy,
            src_path="loc:remote/sub",
            dst_path="loc:dst",
            dry_run=True,
            recursive=True,
        )
        assert [(r["destination"], r["action"]) for r in out] == [
            ("loc:dst/b.txt", "would copy")
        ]
        assert not (remote / "dst").exists()

    def test_a_directory_needs_recursive(self, remote, run_dc):
        out, err, code = run_dc(yd_copy, src_path="loc:remote/sub", dst_path="loc:dst")
        assert code == 1
        assert [r["action"] for r in out] == ["failed"]
        assert "use --recursive to copy it" in " ".join(err.split())
        assert not (remote / "dst").exists()

    @pytest.mark.parametrize("dry_run", [False, True])
    def test_a_missing_source_fails(self, remote, run_dc, dry_run):
        out, err, code = run_dc(
            yd_copy, src_path="loc:remote/nope", dst_path="loc:dst", dry_run=dry_run
        )
        assert code == 1
        assert "'loc:remote/nope' does not exist" in " ".join(err.split())
        # Recorded, as yd data download records a path that is missing
        assert [(r["source"], r["action"]) for r in out] == [
            ("loc:remote/nope", "failed")
        ]

    def test_a_file_at_the_remotes_top_level_is_copied_to_its_path(
        self, remote, run_dc
    ):
        # Having no '/', it must not be taken for a directory and copied into
        # the destination instead
        (remote / "top.txt").write_text("t")
        _, _, code = run_dc(yd_copy, src_path="loc:top.txt", dst_path="loc:renamed.txt")
        assert code == 0
        assert (remote / "renamed.txt").read_text() == "t"

    def test_sync_from_a_file_is_refused(self, remote, run_dc):
        _, err, code = run_dc(
            yd_copy, src_path="loc:remote/a.txt", dst_path="loc:dst", sync=True
        )
        assert code == 2
        assert "--sync mirrors a directory" in " ".join(err.split())

    @pytest.mark.parametrize("dst_path", ["loc:", "loc:remote"])
    def test_sync_to_the_root_or_the_bucket_is_refused(self, remote, run_dc, dst_path):
        _, err, code = run_dc(
            yd_copy, src_path="loc:remote/sub", dst_path=dst_path, sync=True
        )
        assert code == 2
        assert "Nothing was copied" in " ".join(err.split())
        assert (remote / "remote" / "a.txt").exists()

    def test_sync_implies_recursive(self, remote, run_dc):
        _, _, code = run_dc(
            yd_copy, src_path="loc:remote/sub", dst_path="loc:dst", sync=True
        )
        assert code == 0
        assert (remote / "dst" / "b.txt").exists()

    def test_a_sync_dry_run_reports_what_it_would_delete(self, remote, run_dc):
        (remote / "dst").mkdir()
        (remote / "dst" / "b.txt").write_text("kept")
        (remote / "dst" / "stale.txt").write_text("gone")
        out, _, code = run_dc(
            yd_copy,
            src_path="loc:remote/sub",
            dst_path="loc:dst",
            sync=True,
            dry_run=True,
        )
        assert code == 0
        deletions = [r["destination"] for r in out if r["action"] == "would delete"]
        assert deletions == ["loc:dst/stale.txt"]
        assert (remote / "dst" / "stale.txt").exists()

    @pytest.mark.parametrize("argv", [[], ["only-a-source"]])
    def test_both_paths_are_required_as_parsed(self, argv, capsys):
        from yellowdog_cli.utils.args import CLIParser

        with pytest.raises(SystemExit) as raised:
            CLIParser(command="yd-copy", argv=argv)
        assert raised.value.code == 2
        assert "the following arguments are required" in capsys.readouterr().err

    def test_which_rclone_needs_no_paths(self):
        from yellowdog_cli.utils.args import CLIParser

        CLIParser(command="yd-copy", argv=["--which-rclone"])


@needs_rclone
class TestDelete:
    def test_a_file(self, remote, run_dc):
        out, _, code = run_dc(yd_delete, remote_paths=["loc:remote/a.txt"])
        assert code == 0
        assert out == [
            {
                "path": "loc:remote/a.txt",
                "action": "deleted",
                "name": "a.txt",
                "isDir": False,
            }
        ]
        assert not (remote / "remote" / "a.txt").exists()

    @pytest.mark.parametrize("name", ["#notes.txt", ";semi.txt", " lead.txt"])
    def test_a_file_whose_name_a_files_from_list_would_misread(
        self, remote, run_dc, name
    ):
        # rclone reads a '--files-from' list's '#' and ';' lines as comments,
        # and trims leading spaces: a file so named would be recorded as
        # deleted and left in place
        (remote / "remote" / name).write_text("x", encoding="utf-8")
        out, _, code = run_dc(yd_delete, remote_paths=[f"loc:remote/{name}"])
        assert [r["action"] for r in out] == ["deleted"]
        assert code == 0
        assert not (remote / "remote" / name).exists()

    def test_a_file_by_its_absolute_path(self, remote, run_dc):
        # As on a local or SFTP remote whose bucket is an absolute path
        path = f"loc:{remote / 'remote' / 'a.txt'}"
        out, _, code = run_dc(yd_delete, remote_paths=[path])
        assert [(r["path"], r["action"]) for r in out] == [(path, "deleted")]
        assert code == 0
        assert not (remote / "remote" / "a.txt").exists()

    def test_a_glob_with_recursive(self, remote, run_dc):
        out, _, _ = run_dc(yd_delete, remote_paths=["loc:remote/*"], recursive=True)
        assert sorted((r["path"], r["action"]) for r in out) == [
            ("loc:remote/a.txt", "deleted"),
            ("loc:remote/sub", "deleted"),
        ]
        assert not (remote / "remote" / "sub").exists()

    def test_a_directory_without_recursive_fails(self, remote, run_dc):
        # As 'rm' without '-r' does; the file it matched is still deleted
        out, _, code = run_dc(yd_delete, remote_paths=["loc:remote/*"])
        assert sorted((r["path"], r["action"]) for r in out) == [
            ("loc:remote/a.txt", "deleted"),
            ("loc:remote/sub", "failed"),
        ]
        assert code == 1
        assert (remote / "remote" / "sub" / "b.txt").exists()

    def test_what_was_confirmed_is_what_is_deleted(self, remote, run_dc, monkeypatch):
        # A file that starts matching after the confirmation is not deleted:
        # the matches are listed once
        def confirm(question):
            (remote / "remote" / "late.txt").write_text("late")
            return True

        monkeypatch.setattr(yd_delete, "confirmed", confirm)
        out, _, code = run_dc(yd_delete, remote_paths=["loc:remote/*.txt"])
        assert [r["path"] for r in out] == ["loc:remote/a.txt"]
        assert (remote / "remote" / "late.txt").exists()
        assert code == 0

    def test_an_unanswerable_prompt_stops_without_a_failed_record(
        self, remote, run_dc, monkeypatch
    ):
        # Reported once, by the wrapper, rather than recorded as each path's
        # failed deletion and asked again for the next
        from yellowdog_cli.utils.interactive import NoAnswerToPrompt

        asked: list[str] = []

        def confirm(question):
            asked.append(question)
            raise NoAnswerToPrompt()

        monkeypatch.setattr(yd_delete, "confirmed", confirm)
        out, _, code = run_dc(
            yd_delete, remote_paths=["loc:remote/a.txt", "loc:remote/sub/b.txt"]
        )
        assert code == 1
        assert len(asked) == 1
        assert not any(r.get("action") == "failed" for r in out)
        assert (remote / "remote" / "a.txt").exists()

    def test_a_path_already_gone_is_skipped(self, remote, run_dc):
        out, _, code = run_dc(
            yd_delete, remote_paths=["loc:remote/nope", "loc:remote/zz*"]
        )
        assert [(r["path"], r["action"]) for r in out] == [
            ("loc:remote/nope", "skipped"),
            ("loc:remote/zz*", "skipped"),
        ]
        assert code == 0

    def test_an_empty_directory_is_deleted(self, remote, run_dc):
        (remote / "remote" / "empty").mkdir()
        out, _, code = run_dc(
            yd_delete, remote_paths=["loc:remote/empty"], recursive=True
        )
        assert [r["action"] for r in out] == ["deleted"]
        assert not (remote / "remote" / "empty").exists()
        assert code == 0

    def test_a_failure_does_not_stop_the_rest(self, remote, run_dc, monkeypatch):
        import yellowdog_cli.utils.dataclient.operations as dcu

        real = dcu.delete_item

        def delete_item(config, path, is_dir):
            if path.endswith("a.txt"):
                dcu.record_deletion(path, is_dir, "failed", error="refused")
                return False
            return real(config, path, is_dir)

        monkeypatch.setattr(dcu, "delete_item", delete_item)
        out, err, code = run_dc(
            yd_delete,
            remote_paths=["loc:remote/a.txt", "loc:remote/sub"],
            recursive=True,
        )
        assert [r["action"] for r in out] == ["failed", "deleted"]
        assert code == 1
        assert "1 item failed to delete" in " ".join(err.split())

    @pytest.mark.parametrize(
        "paths", [["loc:"], ["loc:remote"], ["loc:remote/"], ["loc:*"]]
    )
    def test_the_root_or_the_bucket_is_refused(self, remote, run_dc, paths):
        _, err, code = run_dc(yd_delete, remote_paths=paths, recursive=True)
        assert code == 2
        assert "Nothing was deleted" in " ".join(err.split())
        assert (remote / "remote" / "a.txt").exists()

    def test_a_repeated_path_is_deleted_once(self, remote, run_dc):
        out, _, code = run_dc(
            yd_delete, remote_paths=["loc:remote/a.txt", "loc:remote/a.txt"]
        )
        assert [r["action"] for r in out] == ["deleted"]
        assert code == 0

    def test_no_path_without_recursive_is_refused_as_parsed(self, capsys):
        from yellowdog_cli.utils.args import CLIParser

        with pytest.raises(SystemExit) as raised:
            CLIParser(command="yd-delete", argv=[])
        assert raised.value.code == 2
        assert "use --recursive to delete the entire" in capsys.readouterr().err

    def test_a_literal_directory_needs_recursive(self, remote, run_dc):
        out, _, _ = run_dc(yd_delete, remote_paths=["loc:remote/sub"], recursive=True)
        assert out == [
            {
                "path": "loc:remote/sub",
                "action": "deleted",
                "name": "sub/",
                "isDir": True,
            }
        ]
        assert not (remote / "remote" / "sub").exists()

    def test_the_records_are_commanders_selection(self, remote, run_dc):
        qt_guard.require_qt()
        from yellowdog_cli.commander.selection import (
            ObjectSummary,
            parse_object_summaries,
        )

        out, _, _ = run_dc(
            yd_delete, remote_paths=["loc:remote/*"], recursive=True, dry_run=True
        )
        assert sorted(parse_object_summaries(out), key=lambda o: o.path) == [
            ObjectSummary(path="loc:remote/a.txt", name="a.txt", is_dir=False),
            ObjectSummary(path="loc:remote/sub", name="sub/", is_dir=True),
        ]

    def test_dry_run(self, remote, run_dc):
        # The per-item records Commander offers its selection from: the path to
        # pass back, the display name and whether the item is a directory
        out, _, _ = run_dc(
            yd_delete, remote_paths=["loc:remote/*"], recursive=True, dry_run=True
        )
        assert sorted(out, key=lambda r: r["path"]) == [
            {
                "path": "loc:remote/a.txt",
                "action": "would delete",
                "name": "a.txt",
                "isDir": False,
            },
            {
                "path": "loc:remote/sub",
                "action": "would delete",
                "name": "sub/",
                "isDir": True,
            },
        ]
        assert (remote / "remote" / "a.txt").exists()


# ---------------------------------------------------------------------------
# yd-compare
# ---------------------------------------------------------------------------


class TestCompare:
    def test_one_row_per_worker_pool_with_its_properties(self, run, monkeypatch):
        from yellowdog_cli.compare import MatchReport, MatchType, PropertyMatch

        def pm(name, match):
            return PropertyMatch(
                property_name=name,
                task_group_values="tg",
                worker_pool_values="wp",
                match=match,
            )

        report = MatchReport(
            worker_pool_name="pool",
            worker_pool_id=WP_ID,
            worker_pool_status="RUNNING",
            worker_tags=pm("Worker Tags", MatchType.YES),
            task_types=pm("Task Types", MatchType.YES),
            instance_pricing=pm("Instance Pricing", MatchType.YES),
            instance_types=pm("Instance Types", MatchType.YES),
            providers=pm("Providers", MatchType.YES),
            regions=pm("Regions", MatchType.YES),
            namespaces=pm("Namespaces", MatchType.YES),
            ram=pm("RAM", MatchType.NO),
            vcpus=pm("vCPUs", MatchType.YES),
        )
        task_group = SimpleNamespace(
            name="tg1", id="ydid:taskgrp:000000:11111111-1111-1111-1111-111111111111:1"
        )
        monkeypatch.setattr(
            yd_compare,
            "_get_provisioned_worker_pool_by_id",
            lambda _ctx, i: MagicMock(),
        )
        monkeypatch.setattr(
            yd_compare, "_get_task_group_by_id", lambda _ctx, i: task_group
        )
        monkeypatch.setattr(
            yd_compare,
            "WorkerPools",
            lambda _ctx, wps: SimpleNamespace(
                check_task_group_for_matching_worker_pools=lambda task_group: [report]
            ),
        )
        out, _, _ = run(
            yd_compare,
            worker_pool_ids=[WP_ID],
            wr_or_tg_id="ydid:taskgrp:000000:11111111-1111-1111-1111-111111111111:1",
        )
        assert len(out) == 1
        row = out[0]
        assert {k: v for k, v in row.items() if k != "properties"} == {
            "taskGroupName": "tg1",
            "taskGroupId": "ydid:taskgrp:000000:11111111-1111-1111-1111-111111111111:1",
            "workerPoolName": "pool",
            "status": "RUNNING",
            "workerPoolId": WP_ID,
            "workerPoolMatch": "NO",
        }
        assert {
            "property": "RAM",
            "taskGroupRunSpecification": "tg",
            "workerPool": "wp",
            "matchStatus": "NO",
        } in row["properties"]
        assert len(row["properties"]) == 9

    def test_a_pool_that_cannot_be_compared_is_recorded_and_exits_by_its_cause(
        self, run, monkeypatch
    ):
        from yellowdog_cli.compare import FailedComparison

        failure = FailedComparison(
            worker_pool_name="pool",
            worker_pool_id=WP_ID,
            worker_pool_status="RUNNING",
            error=_http_error(404),
        )
        task_group = SimpleNamespace(
            name="tg1", id="ydid:taskgrp:000000:11111111-1111-1111-1111-111111111111:1"
        )
        monkeypatch.setattr(
            yd_compare,
            "_get_provisioned_worker_pool_by_id",
            lambda _ctx, i: MagicMock(),
        )
        monkeypatch.setattr(
            yd_compare, "_get_task_group_by_id", lambda _ctx, i: task_group
        )
        monkeypatch.setattr(
            yd_compare,
            "WorkerPools",
            lambda _ctx, wps: SimpleNamespace(
                check_task_group_for_matching_worker_pools=lambda task_group: [failure]
            ),
        )
        out, err, _ = run(
            yd_compare,
            worker_pool_ids=[WP_ID],
            wr_or_tg_id="ydid:taskgrp:000000:11111111-1111-1111-1111-111111111111:1",
        )
        assert out[0]["workerPoolMatch"] == "FAILED"
        assert out[0]["properties"] == [] and out[0]["error"]
        assert run.exit_code == ExitCode.NOT_FOUND
        assert "Unable to compare Worker Pool 'pool'" in " ".join(err.split())

    def test_a_work_requirement_with_no_task_groups_says_so(self, run, monkeypatch):
        monkeypatch.setattr(
            yd_compare,
            "_get_provisioned_worker_pool_by_id",
            lambda _ctx, i: MagicMock(),
        )
        monkeypatch.setattr(
            yd_compare,
            "_get_work_requirement_by_id",
            lambda _ctx, i: SimpleNamespace(name="wr", id=WR_ID_1, taskGroups=[]),
        )
        out, err, _ = run(yd_compare, worker_pool_ids=[WP_ID], wr_or_tg_id=WR_ID_1)
        assert out == []
        assert "has no Task Groups to compare" in " ".join(err.split())
        assert run.exit_code == 0


# ---------------------------------------------------------------------------
# yd-nodeaction
# ---------------------------------------------------------------------------


class TestNodeAction:
    def test_the_queue_status_table(self, run, monkeypatch):
        from yellowdog_client.model import NodeActionQueueStatus

        client = MagicMock()
        client.worker_pool_client.get_node_actions_by_id.return_value = SimpleNamespace(
            status=NodeActionQueueStatus.EMPTY,
            waiting=[],
            executing=[],
            failed=None,
        )
        out, _, _ = run(yd_nodeaction, client=client, status=True, node_ids=[NODE_ID])
        assert out == [
            {
                "nodeId": NODE_ID,
                "status": "EMPTY",
                "waiting": 0,
                "executing": None,
                "failed": None,
            }
        ]

    def test_the_submission_table(self, run, monkeypatch):
        monkeypatch.setattr(
            yd_nodeaction, "_load_spec", lambda _ctx, f: {"actions": [{}]}
        )
        monkeypatch.setattr(
            yd_nodeaction, "_parse_actions", lambda specs, d: [MagicMock(), MagicMock()]
        )
        monkeypatch.setattr(
            yd_nodeaction,
            "_resolve_targets",
            lambda _ctx: (
                SimpleNamespace(id=WP_ID, name="wp", namespace="ns"),
                [NODE_ID],
                [],
            ),
        )
        out, _, _ = run(
            yd_nodeaction,
            status=False,
            node_action_spec="spec.json",
            content_path=None,
            node_ids=[NODE_ID],
            worker_pool_name=None,
            all_nodes=False,
        )
        assert out == [
            {
                "workerPoolId": WP_ID,
                "nodeId": NODE_ID,
                "actionGroups": None,
                "actions": 2,
                "outcome": "submitted",
            }
        ]


class TestNodeActionOutcomes:
    def _submit(self, run, monkeypatch, **values):
        monkeypatch.setattr(
            yd_nodeaction, "_load_spec", lambda _ctx, f: {"actions": [{}]}
        )
        monkeypatch.setattr(
            yd_nodeaction, "_parse_actions", lambda specs, d: [MagicMock()]
        )
        monkeypatch.setattr(
            yd_nodeaction,
            "_resolve_targets",
            lambda _ctx: (
                SimpleNamespace(id=WP_ID, name="wp", namespace="ns"),
                [NODE_ID],
                [],
            ),
        )
        return run(
            yd_nodeaction,
            status=False,
            node_action_spec="spec.json",
            content_path=None,
            node_ids=[NODE_ID],
            worker_pool_name=None,
            all_nodes=False,
            **values,
        )

    def test_declined_is_skipped(self, run, monkeypatch):
        out, _, _ = self._submit(run, monkeypatch, confirm=False)
        assert [r["outcome"] for r in out] == ["skipped"]

    def test_a_failed_submission_carries_the_error(self, run, monkeypatch):
        client = MagicMock()
        client.worker_pool_client.add_node_actions_for_node_by_id.side_effect = (
            Exception("boom")
        )
        out, err, _ = self._submit(run, monkeypatch, client=client)
        assert out[0]["outcome"] == "failed"
        assert out[0]["error"] == "Failed to submit: boom"
        assert "boom" in err
        assert run.exit_code == 1

    def test_a_refused_submission_exits_5(self, run, monkeypatch):
        client = MagicMock()
        client.worker_pool_client.add_node_actions_for_node_by_id.side_effect = (
            HTTPError("403", response=_response(403))
        )
        out, err, _ = self._submit(run, monkeypatch, client=client)
        assert out[0]["outcome"] == "failed"
        assert run.exit_code == 5
        assert "required permissions" in err


# ---------------------------------------------------------------------------
# yd-version and yd-help: standalone, printing their own documents
# ---------------------------------------------------------------------------


class TestVersion:
    def _run(self, monkeypatch, capsys, *argv):
        monkeypatch.setattr(_sys, "argv", ["yd", *argv])
        yd_version.main()
        return json_loads(capsys.readouterr().out)

    def test_the_versions(self, monkeypatch, capsys):
        monkeypatch.setattr(yd_version, "_jsonnet_version", lambda: "Not installed")
        out = self._run(monkeypatch, capsys, "--json")
        assert set(out) == {
            "cli",
            "sdk",
            "python",
            "jsonnet",
            "rclone",
            "mcp",
            "author",
            "licence",
        }
        assert out["cli"] == yd_version.__version__
        assert out["jsonnet"] is None

    def test_the_author_and_licence(self, monkeypatch, capsys):
        # The plain report's Author and Licence lines, as structured values
        out = self._run(monkeypatch, capsys, "--json")
        assert out["author"] == {
            "name": yd_version.__author__,
            "email": yd_version.__email__,
        }
        assert out["licence"] == yd_version.cli_licence()

    def test_the_sdk_version_is_the_sdks_own(self, monkeypatch, capsys):
        # Read from package metadata, so that naming it imports no SDK
        from yellowdog_client._version import __version__ as sdk_version

        assert self._run(monkeypatch, capsys, "--json")["sdk"] == sdk_version

    def test_the_mcp_sdk_version(self, monkeypatch, capsys):
        # The 'mcp' extra's SDK, read from package metadata without importing
        # it, so yd-version stays standalone and fast
        monkeypatch.setattr(yd_version, "_mcp_version", lambda: "2.9.9")
        assert self._run(monkeypatch, capsys, "--json")["mcp"] == "2.9.9"
        monkeypatch.setattr(yd_version, "_mcp_version", lambda: "Not installed")
        assert self._run(monkeypatch, capsys, "--json")["mcp"] is None

    def test_mcp_alone_prints_the_bare_version_or_exits_1(self, monkeypatch, capsys):
        monkeypatch.setattr(yd_version, "_mcp_version", lambda: "2.9.9")
        monkeypatch.setattr(_sys, "argv", ["yd", "--mcp"])
        yd_version.main()
        assert capsys.readouterr().out.strip() == "2.9.9"
        monkeypatch.setattr(yd_version, "_mcp_version", lambda: "Not installed")
        with pytest.raises(SystemExit) as exit_info:
            yd_version.main()
        assert exit_info.value.code == 1

    def test_the_report_names_the_licence_from_package_metadata(
        self, monkeypatch, capsys
    ):
        # pyproject.toml is the one place the licence is stated
        import tomli

        with open(_Path(__file__).parent.parent / "pyproject.toml", "rb") as f:
            declared = tomli.load(f)["project"]["license"]
        assert yd_version.cli_licence() == declared
        monkeypatch.setattr(_sys, "argv", ["yd"])
        yd_version.main()
        assert f"Licence: {declared}" in capsys.readouterr().out

    def test_an_unknown_licence(self, monkeypatch):
        def not_found(_name):
            raise yd_version.PackageNotFoundError

        monkeypatch.setattr(yd_version, "metadata", not_found)
        assert yd_version.cli_licence() == yd_version.UNKNOWN_LICENCE

    def test_a_missing_rclone_is_null(self, monkeypatch, capsys):
        monkeypatch.setattr(yd_version, "_rclone_version", lambda: "Not installed")
        assert self._run(monkeypatch, capsys, "--json")["rclone"] is None

    def test_json_excludes_the_single_version_options(self, monkeypatch, capsys):
        monkeypatch.setattr(_sys, "argv", ["yd", "--json", "--cli"])
        with pytest.raises(SystemExit) as exit_info:
            yd_version.main()
        assert exit_info.value.code == 2

    def test_debug_adds_the_executable_and_path(self, monkeypatch, capsys):
        out = self._run(monkeypatch, capsys, "--json", "--debug")
        assert out["executable"] == _sys.executable
        assert out["path"] == list(_sys.path)


class TestHelp:
    def test_the_command_list(self, monkeypatch, capsys):
        monkeypatch.setattr(_sys, "argv", ["yd", "--json"])
        yd_help.main()
        out = json_loads(capsys.readouterr().out)
        assert {
            "command": "help",
            "summary": yd_help.COMMANDS["yd-help"].summary,
        } in out
        # The nouns, then the other commands, then the deprecated ones, each
        # in order of name
        groups = [
            [r["command"] for r in out if "verbs" in r],
            [r["command"] for r in out if "verbs" not in r and "deprecated" not in r],
            [r["command"] for r in out if "deprecated" in r],
        ]
        assert [r["command"] for r in out] == [c for group in groups for c in group]
        assert all(group == sorted(group) and group for group in groups)

    def test_without_json_the_listing_is_text(self, monkeypatch, capsys):
        monkeypatch.setattr(_sys, "argv", ["yd"])
        yd_help.main()
        assert "available commands" in capsys.readouterr().out

    @pytest.mark.parametrize("argv, coloured", [((), True), (("--nf",), False)])
    def test_json_is_coloured_on_a_terminal_unless_no_format(
        self, monkeypatch, capsys, argv, coloured
    ):
        from io import StringIO

        from rich.console import Console
        from rich.highlighter import JSONHighlighter

        from yellowdog_cli.utils import printing

        terminal = StringIO()
        monkeypatch.setattr(
            printing,
            "CONSOLE_JSON",
            Console(
                file=terminal,
                force_terminal=True,
                color_system="256",
                highlighter=JSONHighlighter(),
                emoji=False,
            ),
        )
        monkeypatch.setattr(_sys, "argv", ["yd", "--json", *argv])
        yd_help.main()
        out = capsys.readouterr().out
        if coloured:
            assert out == "" and "\x1b[" in terminal.getvalue()
        else:
            assert terminal.getvalue() == "" and json_loads(out)


class TestEntryToName:
    def test_a_directory_is_marked(self):
        from yellowdog_cli.utils.dataclient.operations import entry_to_name

        assert entry_to_name({"Name": "file.txt", "IsDir": False}) == "file.txt"
        assert entry_to_name({"Name": "subdir", "IsDir": True}) == "subdir/"


class TestJoinRemote:
    def test_a_bare_remote_gets_no_slash(self):
        from yellowdog_cli.utils.dataclient.operations import join_remote

        assert join_remote("S3:", "x") == "S3:x"
        assert join_remote("S3:b/", "x") == "S3:b/x"
        assert join_remote("S3:b", "x") == "S3:b/x"


# ---------------------------------------------------------------------------
# The parsers
# ---------------------------------------------------------------------------


class TestRemainingParsers:
    @pytest.mark.parametrize(
        "command, argv",
        [
            ("yd-wait", [WR_ID_1]),
            ("yd-ls", []),
            ("yd-upload", ["f"]),
            ("yd-copy", ["a", "b"]),
            ("yd-compare", [WR_ID_1, WP_ID]),
            ("yd-nodeaction", ["--status"]),
        ],
    )
    def test_json_without_a_short_flag(self, command, argv, capsys):
        from yellowdog_cli.utils.args import CLIParser

        assert CLIParser(command=command, argv=["--json", *argv]).json_output
        with pytest.raises(SystemExit):
            CLIParser(command=command, argv=["-J", *argv])


@needs_rclone
class TestNamesWithWildcardCharacters:
    """
    A name that holds a wildcard character ('data[1].csv') is a path in its
    own right: an entry named exactly as the pattern is what it names, ahead
    of whatever the pattern would match, so it can be listed, downloaded and
    deleted, and deleting it deletes nothing else.
    """

    def test_it_is_listed(self, remote, run_dc):
        (remote / "remote" / "data[1].csv").write_text("x", encoding="utf-8")
        out, _, code = run_dc(yd_ls, remote_paths=["loc:remote/data[1].csv"])
        assert code == 0
        assert [entry["Name"] for entry in out] == ["data[1].csv"]

    def test_it_is_downloaded(self, remote, run_dc):
        (remote / "remote" / "data[1].csv").write_text("x", encoding="utf-8")
        _, _, code = run_dc(
            yd_download, remote_paths=["loc:remote/data[1].csv"], into="out"
        )
        assert code == 0
        assert (remote / "out" / "data[1].csv").read_text(encoding="utf-8") == "x"

    def test_deleting_it_deletes_nothing_else(self, remote, run_dc):
        for name in ("file[ab].txt", "filea.txt", "fileb.txt"):
            (remote / "remote" / name).write_text("x", encoding="utf-8")
        out, _, code = run_dc(yd_delete, remote_paths=["loc:remote/file[ab].txt"])
        assert code == 0
        assert [(r["name"], r["action"]) for r in out] == [("file[ab].txt", "deleted")]
        assert not (remote / "remote" / "file[ab].txt").exists()
        assert (remote / "remote" / "filea.txt").exists()
        assert (remote / "remote" / "fileb.txt").exists()

    def test_a_pattern_with_no_such_entry_still_matches(self, remote, run_dc):
        for name in ("filea.txt", "fileb.txt"):
            (remote / "remote" / name).write_text("x", encoding="utf-8")
        out, _, code = run_dc(yd_ls, remote_paths=["loc:remote/file[ab].txt"])
        assert code == 0
        assert sorted(entry["Name"] for entry in out) == ["filea.txt", "fileb.txt"]


# The names a '--files-from' list would misread, among ordinary ones: a
# '--files-from-raw' list takes each as written
_MANY = ["f1.txt", "f2.txt", "f3.txt", "#notes.txt", ";semi.txt", " lead.txt"]


class TestOneRcloneRunForManyFiles:
    """
    Many files are transferred or deleted in one rclone run, not one each:
    a wildcard's matched files downloaded, the files given to upload, a
    wildcard's files deleted. Each is still recorded, a failed run's by
    whether it arrived (or went).
    """

    @pytest.fixture
    def many(self, remote):
        (remote / "remote" / "many").mkdir()
        for name in _MANY:
            (remote / "remote" / "many" / name).write_text(name, encoding="utf-8")
        return remote

    @pytest.fixture
    def counted(self, monkeypatch):
        import yellowdog_cli.utils.dataclient.operations as dcu

        calls = {"_copy_to": 0, "_copy_files": 0, "_delete_files": 0}
        for name in calls:
            real = getattr(dcu, name)

            def counting(*args, _real=real, _name=name, **kwargs):
                calls[_name] += 1
                return _real(*args, **kwargs)

            monkeypatch.setattr(dcu, name, counting)
        return calls

    def test_a_wildcards_files_download_in_one_run(self, many, run_dc, counted):
        out, _, code = run_dc(
            yd_download, remote_paths=["loc:remote/many/*.txt"], into="got"
        )
        assert code == 0
        assert counted["_copy_files"] == 1 and counted["_copy_to"] == 0
        assert sorted(r["action"] for r in out) == ["downloaded"] * len(_MANY)
        for name in _MANY:
            assert (many / "got" / name).read_text(encoding="utf-8") == name

    def test_a_failed_run_records_each_file_by_whether_it_arrived(
        self, many, run_dc, monkeypatch
    ):
        import yellowdog_cli.utils.dataclient.operations as dcu

        real = dcu._copy_files

        def partly(rclone, src_dir, dst_dir, names):
            real(rclone, src_dir, dst_dir, [n for n in names if n != "f2.txt"])
            return SimpleNamespace(returncode=1, stderr="interrupted")

        monkeypatch.setattr(dcu, "_copy_files", partly)
        out, _, code = run_dc(
            yd_download, remote_paths=["loc:remote/many/*.txt"], into="got"
        )
        assert code == 1
        failed = [r["source"] for r in out if r["action"] == "failed"]
        assert failed == ["loc:remote/many/f2.txt"]

    def test_the_files_given_upload_in_one_run(self, many, run_dc, counted):
        for name in _MANY:
            (many / name).write_text(name, encoding="utf-8")
        out, _, code = run_dc(yd_upload, local_paths=_MANY, destination="up/")
        assert code == 0
        assert counted["_copy_files"] == 1 and counted["_copy_to"] == 0
        assert [r["action"] for r in out] == ["uploaded"] * len(_MANY)
        for name in _MANY:
            assert (many / "remote" / "up" / name).read_text(encoding="utf-8") == name

    def test_a_wildcards_files_delete_in_one_run(self, many, run_dc, counted):
        out, _, code = run_dc(yd_delete, remote_paths=["loc:remote/many/*.txt"])
        assert code == 0
        assert counted["_delete_files"] == 1
        assert sorted(r["action"] for r in out) == ["deleted"] * len(_MANY)
        assert list((many / "remote" / "many").iterdir()) == []

    def _failed_delete(self, monkeypatch, delete_some: bool, listing_fails: bool):
        """
        Make the delete run fail, having deleted all but f2.txt if
        'delete_some', and the listing that checks it fail too if
        'listing_fails'.
        """
        import yellowdog_cli.utils.dataclient.operations as dcu

        real_delete, real_lsjson = dcu._delete_files, dcu._lsjson
        ran = []

        def failing_delete(rclone, remote_dir, names):
            if delete_some:
                real_delete(rclone, remote_dir, [n for n in names if n != "f2.txt"])
            ran.append(True)
            return SimpleNamespace(returncode=1, stderr="connection reset")

        def lsjson(*args, **kwargs):
            if ran and listing_fails:
                raise RuntimeError("connection reset")
            return real_lsjson(*args, **kwargs)

        monkeypatch.setattr(dcu, "_delete_files", failing_delete)
        monkeypatch.setattr(dcu, "_lsjson", lsjson)

    def test_a_failed_delete_records_each_file_by_whether_it_went(
        self, many, run_dc, monkeypatch
    ):
        self._failed_delete(monkeypatch, delete_some=True, listing_fails=False)
        out, _, code = run_dc(yd_delete, remote_paths=["loc:remote/many/*.txt"])
        assert code == 1
        failed = [r["path"] for r in out if r["action"] == "failed"]
        assert failed == ["loc:remote/many/f2.txt"]

    def test_a_failed_delete_that_cannot_be_checked_records_every_file_failed(
        self, many, run_dc, monkeypatch
    ):
        # As when the connection is lost: nothing is known to have gone
        self._failed_delete(monkeypatch, delete_some=False, listing_fails=True)
        out, _, code = run_dc(yd_delete, remote_paths=["loc:remote/many/*.txt"])
        assert code == 1
        assert [r["action"] for r in out] == ["failed"] * len(_MANY)
        assert len(list((many / "remote" / "many").iterdir())) == len(_MANY)


def test_a_long_list_of_names_is_summarised():
    from yellowdog_cli.utils.dataclient.operations import summarise_names

    names = [f"f{i}" for i in range(15)]
    assert summarise_names(names) == (
        ", ".join(f"'f{i}'" for i in range(10)) + " and 5 more"
    )
    assert summarise_names(["a", "b"]) == "'a', 'b'"
