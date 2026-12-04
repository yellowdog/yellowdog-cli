"""
yd-provision and yd-instantiate: '--target' overrides the specification
file as well as the configuration, yd-provision's node counts are made
consistent in the specification as it will be sent (not in the TOML values
before they are merged), a missing 'templateId' is a failure, and a failed
Platform call keeps the exit code its kind of failure has. A JSON
specification is sent through the SDK, as the TOML path is: its parts become
the SDK models unchanged, a property the model lacks is warned of and left
out, and '--report' works with one. yd-provision's '--report', like
yd-instantiate's, tests the first batch's Compute Requirement and
provisions nothing.

Each test drives the command's real main() through main_wrapper, with the
client mocked.
"""

from datetime import timedelta
from json import dumps as json_dumps
from json import loads as json_loads
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
import requests
from requests import HTTPError, Response
from yellowdog_client.common.json import Json
from yellowdog_client.model import AutoShutdown

import yellowdog_cli.instantiate as yd_instantiate
import yellowdog_cli.provision as yd_provision
import yellowdog_cli.utils.follow_utils as follow_utils_module
import yellowdog_cli.utils.interactive as interactive_module
import yellowdog_cli.utils.printing as printing_module
import yellowdog_cli.utils.provision_utils as provision_utils_module
import yellowdog_cli.utils.results as results_module
import yellowdog_cli.utils.wrapper as wrapper_module
from yellowdog_cli.utils import output_settings
from yellowdog_cli.utils.config_types import ConfigWorkerPool
from yellowdog_cli.utils.exit_codes import ExitCode
from yellowdog_cli.utils.results import reset_results

CRT_ID = "ydid:crt:000000:00000000-0000-0000-0000-000000000000"
CR_ID = "ydid:compreq:000000:11111111-2222-3333-4444-555555555555"
WP_ID = "ydid:wrkrpool:000000:11111111-2222-3333-4444-555555555555"

_DEFAULTS = {
    "json_output": False,
    "dry_run": False,
    "quiet": False,
    "count_only": False,
    "ids_only": False,
    "csv_output": False,
    "follow": False,
    "auto_cr": False,
    "yes": True,
    "no_format": True,
    "print_pid": False,
    "debug": False,
    "validate": False,
    "jsonnet_dry_run": False,
    "progress": False,
    "target": None,
    "content_path": None,
    "worker_pool_file": None,
    "worker_pool_file_positional": None,
    "compute_requirement": None,
    "compute_requirement_file_positional": None,
    "report": False,
    "hide_user_data": False,
    "output_file": None,
}


def _response(status: int, text: str = "platform says no") -> Response:
    response = Response()
    response.status_code = status
    response._content = text.encode()
    return response


@pytest.fixture()
def run(monkeypatch, capsys):
    """
    Return run(module, config_wp, client=None, user_data=None,
    template_id=None, **args): run module.main() through the wrapper and
    return (stdout, client), the exit code left in run.exit_code and stderr
    in run.err. 'user_data' and 'template_id' stand in for
    get_user_data_property(), which otherwise returns None, and
    get_template_id(), which otherwise returns CRT_ID.
    """
    reset_results()

    def _run(
        module,
        config_wp: ConfigWorkerPool,
        client=None,
        user_data=None,
        template_id=None,
        **values,
    ):
        args = MagicMock(**{**_DEFAULTS, **values})
        client = client or MagicMock()
        # The command takes a RunContext, built from the wrapper's own
        for target in (
            results_module,
            printing_module,
            interactive_module,
            wrapper_module,
        ):
            if hasattr(target, "ARGS_PARSER"):
                monkeypatch.setattr(target, "ARGS_PARSER", args)
        output_settings.configure_output(args)
        monkeypatch.setattr(wrapper_module, "CLIENT", client)
        monkeypatch.setattr(
            wrapper_module,
            "CONFIG_COMMON",
            MagicMock(namespace="ns", name_tag="tag", url="https://u", use_pac=False),
        )
        monkeypatch.setattr(module, "CONFIG_WP", config_wp)
        monkeypatch.setattr(
            module, "warn_of_undefined_worker_pool_variables", lambda: None
        )
        monkeypatch.setattr(
            module, "get_template_id", template_id or (lambda *a, **k: CRT_ID)
        )
        monkeypatch.setattr(
            module, "get_user_data_property", user_data or (lambda *a: None)
        )
        monkeypatch.setattr(module, "link_entity", lambda *a: "[link]")
        with pytest.raises(SystemExit) as exit_info:
            module.main()
        _run.exit_code = exit_info.value.code  # type: ignore[attr-defined]
        out, _run.err = capsys.readouterr()  # type: ignore[attr-defined]
        return out, client

    yield _run
    reset_results()


@pytest.fixture()
def wp_file(tmp_path):
    def _write(usage: dict, properties: dict) -> str:
        path = tmp_path / "wp.json"
        path.write_text(
            json_dumps(
                {
                    "requirementTemplateUsage": {"templateId": CRT_ID, **usage},
                    "provisionedProperties": properties,
                }
            )
        )
        return str(path)

    return _write


@pytest.fixture()
def cr_file(tmp_path):
    def _write(usage: dict) -> str:
        path = tmp_path / "cr.json"
        path.write_text(json_dumps({"templateId": CRT_ID, **usage}))
        return str(path)

    return _write


def _provision_dry_run(run, path: str, config_wp=None, **values) -> dict:
    out, _ = run(
        yd_provision,
        config_wp or ConfigWorkerPool(),
        dry_run=True,
        json_output=True,
        worker_pool_file_positional=path,
        **values,
    )
    return json_loads(out)


# ---------------------------------------------------------------------------
# yd-provision: '--target' and the node counts, with a specification file
# ---------------------------------------------------------------------------


class TestProvisionSpecificationNodeCounts:
    def test_target_overrides_the_specification(self, run, wp_file):
        path = wp_file({"targetInstanceCount": 2}, {"maxNodes": 3})
        document = _provision_dry_run(run, path, target=10)
        assert document["requirementTemplateUsage"]["targetInstanceCount"] == 10
        # Raised to match, as the TOML path raises it
        assert document["provisionedProperties"]["maxNodes"] == 10

    def test_target_is_inserted_where_the_specification_has_none(self, run, wp_file):
        path = wp_file({}, {"maxNodes": 3})
        document = _provision_dry_run(run, path, target=2)
        assert document["requirementTemplateUsage"]["targetInstanceCount"] == 2
        assert document["provisionedProperties"]["maxNodes"] == 3

    def test_without_target_the_specification_is_kept(self, run, wp_file):
        path = wp_file({"targetInstanceCount": 2}, {"maxNodes": 3})
        document = _provision_dry_run(run, path)
        assert document["requirementTemplateUsage"]["targetInstanceCount"] == 2
        assert document["provisionedProperties"]["maxNodes"] == 3

    def test_toml_values_are_rationalised_with_the_specifications(self, run, wp_file):
        # 'minNodes' from the TOML file, the target from the specification:
        # each is only consistent with the other once merged
        path = wp_file({"targetInstanceCount": 2}, {"maxNodes": 3})
        document = _provision_dry_run(
            run, path, ConfigWorkerPool(min_nodes=4, min_nodes_set=True)
        )
        assert document["provisionedProperties"]["minNodes"] == 4
        assert document["requirementTemplateUsage"]["targetInstanceCount"] == 4
        assert document["provisionedProperties"]["maxNodes"] == 4

    def test_unset_toml_counts_are_not_reported_as_adjusted(self, run, wp_file):
        # ConfigWorkerPool()'s maxNodes of 0 is not reported as 'increased' to
        # 1, since the value is never sent
        path = wp_file({"targetInstanceCount": 2}, {"maxNodes": 3})
        out, _ = run(
            yd_provision,
            ConfigWorkerPool(),
            dry_run=True,
            worker_pool_file_positional=path,
        )
        assert "Increasing" not in out

    def test_counts_absent_from_the_specification_are_left_absent(self, run, wp_file):
        path = wp_file({"targetInstanceCount": 2}, {})
        document = _provision_dry_run(run, path)
        assert "maxNodes" not in document["provisionedProperties"]
        assert "minNodes" not in document["provisionedProperties"]


class TestRationalisedNodeCounts:
    @staticmethod
    def rationalised(*counts):
        return yd_provision._rationalised_node_counts(*counts)

    def test_consistent_counts_are_unchanged(self):
        assert self.rationalised(1, 2, 3) == (1, 2, 3)

    def test_negative_minimum_is_raised_to_zero(self):
        assert self.rationalised(-1, 2, 3) == (0, 2, 3)

    def test_target_is_raised_to_the_minimum(self):
        assert self.rationalised(4, 2, 5) == (4, 4, 5)

    def test_maximum_is_raised_to_the_target(self):
        assert self.rationalised(0, 10, 3) == (0, 10, 10)

    def test_zero_maximum_is_raised_to_one(self):
        assert self.rationalised(0, 0, 0) == (0, 0, 1)
        assert self.rationalised(None, None, 0) == (None, None, 1)

    def test_unknown_counts_are_neither_adjusted_nor_compared(self):
        assert self.rationalised(None, 10, None) == (None, 10, None)
        assert self.rationalised(4, None, 2) == (4, None, 2)


# ---------------------------------------------------------------------------
# yd-provision: failures
# ---------------------------------------------------------------------------


class TestProvisionFailures:
    def test_missing_template_id_is_a_failure(self, run):
        run(yd_provision, ConfigWorkerPool())
        assert run.exit_code == ExitCode.FAILURE

    @pytest.mark.parametrize(
        ("error", "code"),
        [
            (HTTPError("nope", response=_response(404)), ExitCode.NOT_FOUND),
            (HTTPError("nope", response=_response(503)), ExitCode.PLATFORM),
            (requests.ConnectionError("refused"), ExitCode.CONNECTION),
        ],
    )
    def test_toml_path_keeps_the_exit_code(self, run, error, code):
        client = MagicMock()
        client.worker_pool_client.provision_worker_pool.side_effect = error
        run(
            yd_provision,
            ConfigWorkerPool(template_id=CRT_ID, target_instance_count=1),
            client=client,
        )
        assert run.exit_code == code

    @pytest.mark.parametrize(
        ("status", "code"),
        [
            (401, ExitCode.AUTHENTICATION),
            (404, ExitCode.NOT_FOUND),
            (500, ExitCode.PLATFORM),
        ],
    )
    def test_json_path_keeps_the_exit_code(self, run, wp_file, status, code):
        client = MagicMock()
        client.worker_pool_client.provision_worker_pool.side_effect = HTTPError(
            "nope", response=_response(status)
        )
        run(
            yd_provision,
            ConfigWorkerPool(),
            client=client,
            worker_pool_file_positional=wp_file({"targetInstanceCount": 1}, {}),
        )
        assert run.exit_code == code


# ---------------------------------------------------------------------------
# yd-instantiate
# ---------------------------------------------------------------------------


class TestInstantiate:
    def test_target_overrides_the_specification(self, run, cr_file):
        out, _ = run(
            yd_instantiate,
            ConfigWorkerPool(),
            dry_run=True,
            json_output=True,
            target=7,
            compute_requirement_file_positional=cr_file({"targetInstanceCount": 2}),
        )
        assert json_loads(out)["targetInstanceCount"] == 7

    def test_without_target_the_specification_is_kept(self, run, cr_file):
        out, _ = run(
            yd_instantiate,
            ConfigWorkerPool(target_instance_count=5),
            dry_run=True,
            json_output=True,
            compute_requirement_file_positional=cr_file({"targetInstanceCount": 2}),
        )
        assert json_loads(out)["targetInstanceCount"] == 2

    @pytest.mark.parametrize(
        ("error", "code"),
        [
            (HTTPError("nope", response=_response(404)), ExitCode.NOT_FOUND),
            (requests.ConnectionError("refused"), ExitCode.CONNECTION),
        ],
    )
    def test_toml_path_keeps_the_exit_code(self, run, error, code):
        client = MagicMock()
        client.compute_client.provision_compute_requirement_template.side_effect = error
        run(
            yd_instantiate,
            ConfigWorkerPool(template_id=CRT_ID, target_instance_count=1),
            client=client,
        )
        assert run.exit_code == code

    def test_json_path_keeps_the_exit_code(self, run, cr_file):
        client = MagicMock()
        client.compute_client.provision_compute_requirement_template.side_effect = (
            HTTPError("nope", response=_response(503))
        )
        run(
            yd_instantiate,
            ConfigWorkerPool(),
            client=client,
            compute_requirement_file_positional=cr_file({"targetInstanceCount": 1}),
        )
        assert run.exit_code == ExitCode.PLATFORM


# ---------------------------------------------------------------------------
# A JSON specification, sent through the SDK
# ---------------------------------------------------------------------------

_USAGE = {
    "targetInstanceCount": 2,
    "instanceTags": {"purpose": "test"},
    "userData": "#!/bin/bash\necho hi\n",
}
_PROPERTIES = {
    "minNodes": 0,
    "maxNodes": 2,
    "workerTag": "wt",
    "nodeBootTimeout": "PT12M",
    "idleNodeShutdown": {"enabled": True, "timeout": "PT7M"},
    "idlePoolShutdown": {"enabled": False},
    "createNodeWorkers": {"targetType": "PER_VCPU", "targetCount": 2.0},
    "metricsEnabled": False,
    "provisioningPriority": 0,
}


class TestJsonSpecificationsThroughTheSdk:
    def test_a_worker_pool_is_provisioned_as_specified(self, run, wp_file):
        client = MagicMock()
        client.worker_pool_client.provision_worker_pool.return_value = SimpleNamespace(
            id=WP_ID
        )
        out, _ = run(
            yd_provision,
            ConfigWorkerPool(),
            client=client,
            json_output=True,
            worker_pool_file_positional=wp_file(_USAGE, _PROPERTIES),
        )
        assert run.exit_code == 0
        (usage, properties), _ = (
            client.worker_pool_client.provision_worker_pool.call_args
        )
        assert Json.dump(usage).items() >= {**_USAGE, "templateId": CRT_ID}.items()
        assert Json.dump(usage)["requirementNamespace"] == "ns"
        assert Json.dump(properties) == _PROPERTIES
        assert json_loads(out)["id"] == WP_ID

    def test_a_compute_requirement_is_provisioned_as_specified(self, run, cr_file):
        client = MagicMock()
        client.compute_client.provision_compute_requirement_template.return_value = (
            SimpleNamespace(id=CR_ID)
        )
        out, _ = run(
            yd_instantiate,
            ConfigWorkerPool(),
            client=client,
            json_output=True,
            compute_requirement_file_positional=cr_file(_USAGE),
        )
        assert run.exit_code == 0
        (usage,), _ = (
            client.compute_client.provision_compute_requirement_template.call_args
        )
        assert Json.dump(usage).items() >= {**_USAGE, "templateId": CRT_ID}.items()
        assert json_loads(out)["id"] == CR_ID

    def test_a_property_the_model_lacks_is_warned_of_and_left_out(self, run, cr_file):
        client = MagicMock()
        client.compute_client.provision_compute_requirement_template.return_value = (
            SimpleNamespace(id=CR_ID)
        )
        out, _ = run(
            yd_instantiate,
            ConfigWorkerPool(),
            client=client,
            compute_requirement_file_positional=cr_file(
                {"targetInstanceCount": 1, "notAProperty": 7}
            ),
        )
        assert run.exit_code == 0
        (usage,), _ = (
            client.compute_client.provision_compute_requirement_template.call_args
        )
        assert "notAProperty" not in Json.dump(usage)
        assert "Ignoring unexpected property 'notAProperty'" in out + run.err

    def test_report_works_with_a_json_specification(self, run, cr_file, monkeypatch):
        printed = MagicMock()
        monkeypatch.setattr(
            provision_utils_module, "print_compute_template_test_result", printed
        )
        client = MagicMock()
        run(
            yd_instantiate,
            ConfigWorkerPool(),
            client=client,
            report=True,
            compute_requirement_file_positional=cr_file({"targetInstanceCount": 1}),
        )
        assert run.exit_code == 0
        (usage,), _ = client.compute_client.test_compute_requirement_template.call_args
        assert usage.templateId == CRT_ID
        printed.assert_called_once()
        client.compute_client.provision_compute_requirement_template.assert_not_called()


# ---------------------------------------------------------------------------
# yd-provision: the template lookup, with a specification file
# ---------------------------------------------------------------------------


class TestProvisionTemplateLookup:
    def test_a_template_not_found_is_not_a_key_error_in_the_file(self, run, wp_file):
        from yellowdog_cli.utils.exit_codes import NotFoundError

        def _not_found(*a, **k):
            raise NotFoundError("Compute Requirement Template 'nope' not found")

        run(
            yd_provision,
            ConfigWorkerPool(),
            template_id=_not_found,
            worker_pool_file_positional=wp_file({"targetInstanceCount": 1}, {}),
        )
        assert run.exit_code == ExitCode.NOT_FOUND
        # Not quoted, as a KeyError's message would be
        assert run.err.endswith(
            "ERROR : Compute Requirement Template 'nope' not found\n"
        )
        assert "has no" not in run.err

    def test_no_template_id_anywhere_is_reported_as_such(self, run, tmp_path):
        path = tmp_path / "wp.json"
        path.write_text(
            json_dumps(
                {
                    "requirementTemplateUsage": {"targetInstanceCount": 1},
                    "provisionedProperties": {},
                }
            )
        )
        run(yd_provision, ConfigWorkerPool(), worker_pool_file_positional=str(path))
        assert run.exit_code == ExitCode.FAILURE
        assert "No 'templateId' supplied" in run.err


# ---------------------------------------------------------------------------
# Reading the TOML user data: once, and only when it is used
# ---------------------------------------------------------------------------


class _UserData:
    """
    A get_user_data_property() stand-in that counts its calls.
    """

    def __init__(self, value: str | None = "#!/bin/sh"):
        self.value = value
        self.calls = 0

    def __call__(self, *args):
        self.calls += 1
        return self.value


class TestUserData:
    def test_provision_reads_it_once_for_every_batch(self, run):
        user_data = _UserData()
        client = MagicMock()
        client.worker_pool_client.provision_worker_pool.return_value = MagicMock(
            id="ydid:wrkrpool:000000:1", name="wp"
        )
        run(
            yd_provision,
            ConfigWorkerPool(
                template_id=CRT_ID,
                target_instance_count=3,
                max_nodes=3,
                compute_requirement_batch_size=1,
            ),
            client=client,
            user_data=user_data,
        )
        assert run.exit_code == ExitCode.SUCCESS
        assert client.worker_pool_client.provision_worker_pool.call_count == 3
        assert user_data.calls == 1
        for call in client.worker_pool_client.provision_worker_pool.call_args_list:
            assert call.args[0].userData == "#!/bin/sh"

    def test_instantiate_reads_it_once_for_every_batch(self, run):
        user_data = _UserData()
        client = MagicMock()
        client.compute_client.provision_compute_requirement_template.return_value = (
            MagicMock(id="ydid:compreq:000000:1", name="cr")
        )
        run(
            yd_instantiate,
            ConfigWorkerPool(
                template_id=CRT_ID,
                target_instance_count=3,
                compute_requirement_batch_size=1,
            ),
            client=client,
            user_data=user_data,
        )
        assert run.exit_code == ExitCode.SUCCESS
        provision = client.compute_client.provision_compute_requirement_template
        assert provision.call_count == 3
        assert user_data.calls == 1
        for call in provision.call_args_list:
            assert call.args[0].userData == "#!/bin/sh"

    def test_provision_skips_it_when_the_specification_has_user_data(
        self, run, wp_file
    ):
        user_data = _UserData()
        path = wp_file({"targetInstanceCount": 1, "userData": "spec"}, {})
        document = _provision_dry_run(run, path, user_data=user_data)
        assert user_data.calls == 0
        assert document["requirementTemplateUsage"]["userData"] == "spec"

    def test_provision_inserts_it_when_the_specification_has_none(self, run, wp_file):
        user_data = _UserData()
        path = wp_file({"targetInstanceCount": 1}, {})
        document = _provision_dry_run(run, path, user_data=user_data)
        assert user_data.calls == 1
        assert document["requirementTemplateUsage"]["userData"] == "#!/bin/sh"

    def test_instantiate_skips_it_when_the_specification_has_user_data(
        self, run, cr_file
    ):
        user_data = _UserData()
        out, _ = run(
            yd_instantiate,
            ConfigWorkerPool(),
            user_data=user_data,
            dry_run=True,
            json_output=True,
            compute_requirement_file_positional=cr_file({"userData": "spec"}),
        )
        assert user_data.calls == 0
        assert json_loads(out)["userData"] == "spec"

    def test_instantiate_inserts_it_when_the_specification_has_none(self, run, cr_file):
        user_data = _UserData()
        out, _ = run(
            yd_instantiate,
            ConfigWorkerPool(),
            user_data=user_data,
            dry_run=True,
            json_output=True,
            compute_requirement_file_positional=cr_file({}),
        )
        assert user_data.calls == 1
        assert json_loads(out)["userData"] == "#!/bin/sh"


SCRIPT = "#!/bin/sh\necho one\necho two\n"
SUMMARY = "<user data: 28 characters, 3 lines>"


class TestHideUserData:
    """
    '--hide-user-data' summarises the User Data in each dry run's output, as
    text and as the '--json' document, on the specification and the
    configuration paths alike.
    """

    def test_provision_specification_json(self, run, wp_file):
        path = wp_file({"targetInstanceCount": 1, "userData": SCRIPT}, {})
        document = _provision_dry_run(run, path, hide_user_data=True)
        assert document["requirementTemplateUsage"]["userData"] == SUMMARY

    def test_provision_specification_text(self, run, wp_file):
        path = wp_file({"targetInstanceCount": 1, "userData": SCRIPT}, {})
        out, _ = run(
            yd_provision,
            ConfigWorkerPool(),
            dry_run=True,
            hide_user_data=True,
            worker_pool_file_positional=path,
        )
        assert SUMMARY in out
        assert "echo one" not in out

    @pytest.mark.parametrize("json_output", [True, False])
    def test_provision_configuration(self, run, json_output):
        out, _ = run(
            yd_provision,
            ConfigWorkerPool(template_id=CRT_ID, target_instance_count=1),
            user_data=_UserData(SCRIPT),
            dry_run=True,
            json_output=json_output,
            hide_user_data=True,
        )
        assert run.exit_code == ExitCode.SUCCESS
        if json_output:
            document = json_loads(out)
            assert document["requirementTemplateUsage"]["userData"] == SUMMARY
        else:
            assert SUMMARY in out
            assert "echo one" not in out

    @pytest.mark.parametrize("json_output", [True, False])
    def test_instantiate_specification(self, run, cr_file, json_output):
        out, _ = run(
            yd_instantiate,
            ConfigWorkerPool(),
            dry_run=True,
            json_output=json_output,
            hide_user_data=True,
            compute_requirement_file_positional=cr_file({"userData": SCRIPT}),
        )
        if json_output:
            assert json_loads(out)["userData"] == SUMMARY
        else:
            assert SUMMARY in out
            assert "echo one" not in out

    @pytest.mark.parametrize("json_output", [True, False])
    def test_instantiate_configuration(self, run, json_output):
        out, _ = run(
            yd_instantiate,
            ConfigWorkerPool(template_id=CRT_ID, target_instance_count=1),
            user_data=_UserData(SCRIPT),
            dry_run=True,
            json_output=json_output,
            hide_user_data=True,
        )
        assert run.exit_code == ExitCode.SUCCESS
        if json_output:
            assert json_loads(out)["userData"] == SUMMARY
        else:
            assert SUMMARY in out
            assert "echo one" not in out

    def test_without_it_the_script_is_shown(self, run, wp_file):
        path = wp_file({"targetInstanceCount": 1, "userData": SCRIPT}, {})
        document = _provision_dry_run(run, path)
        assert document["requirementTemplateUsage"]["userData"] == SCRIPT


# ---------------------------------------------------------------------------
# yd-provision: how the TOML path and the merged values are reported
# ---------------------------------------------------------------------------


class TestProvisioningPriority:
    def test_the_configured_priority_is_provisioned(self, run):
        out, _ = run(
            yd_provision,
            ConfigWorkerPool(
                template_id=CRT_ID,
                target_instance_count=1,
                provisioning_priority=2.5,
            ),
            dry_run=True,
            json_output=True,
        )
        assert json_loads(out)["provisionedProperties"]["provisioningPriority"] == 2.5

    def test_it_fills_in_a_specification_without_one(self, run, wp_file):
        path = wp_file({}, {})
        document = _provision_dry_run(
            run, path, ConfigWorkerPool(provisioning_priority=10)
        )
        assert document["provisionedProperties"]["provisioningPriority"] == 10

    def test_a_specifications_own_priority_is_kept(self, run, wp_file):
        path = wp_file({}, {"provisioningPriority": 5})
        document = _provision_dry_run(
            run, path, ConfigWorkerPool(provisioning_priority=10)
        )
        assert document["provisionedProperties"]["provisioningPriority"] == 5


class TestProvisionMessages:
    def test_timeouts_are_whole_minutes_and_disabled_is_plain(self, run):
        out, _ = run(
            yd_provision,
            ConfigWorkerPool(
                template_id=CRT_ID,
                target_instance_count=1,
                max_nodes=1,
                idle_node_timeout=0,
                idle_pool_timeout=2.5,
            ),
            dry_run=True,
        )
        assert "Node boot time limit is 10 minutes" in out
        assert "Node idle shutdown is disabled" in out
        assert "**" not in out
        assert "with a delay of 2.5 minutes" in out

    def test_merged_values_are_traced_as_json(self, run, wp_file):
        run(
            yd_provision,
            ConfigWorkerPool(),
            dry_run=True,
            debug=True,
            worker_pool_file_positional=wp_file({"targetInstanceCount": 1}, {}),
        )
        trace = run.err
        assert (
            "Setting 'provisionedProperties.idleNodeShutdown':"
            ' \'{"enabled": true, "timeout": "PT5M"}\''
        ) in trace
        assert "Setting 'provisionedProperties.metricsEnabled': 'false'" in trace
        setting_lines = [line for line in trace.splitlines() if "Setting '" in line]
        assert not any("True" in line or "False" in line for line in setting_lines)


class TestMinutes:
    @pytest.mark.parametrize(
        "minutes, shown",
        [
            (10.0, "10 minutes"),
            (0.5, "0.5 minutes"),
            (1.0, "1 minute"),
            (1440.0, "1,440 minutes"),
        ],
    )
    def test_whole_minutes_lose_their_fraction(self, minutes, shown):
        from yellowdog_cli.utils.printing import counted

        assert counted(minutes, "minute") == shown


# ---------------------------------------------------------------------------
# yd-provision: what is reported, and what a specification cannot do
# ---------------------------------------------------------------------------


class TestProvisionReporting:
    def test_merged_user_data_is_described_not_traced(self, run, wp_file):
        run(
            yd_provision,
            ConfigWorkerPool(user_data_file="boot.sh"),
            user_data=_UserData("export TOKEN=s3cret\n"),
            dry_run=True,
            debug=True,
            worker_pool_file_positional=wp_file({"targetInstanceCount": 1}, {}),
        )
        (setting,) = [
            line
            for line in run.err.splitlines()
            if "Setting 'requirementTemplateUsage.userData'" in line
        ]
        assert "from 'boot.sh' (20 characters)" in setting
        assert "s3cret" not in setting

    def test_a_missing_section_names_the_file_and_the_property(self, run, tmp_path):
        path = tmp_path / "wp.json"
        path.write_text(
            json_dumps({"requirementTemplateUsage": {"templateId": CRT_ID}})
        )
        run(yd_provision, ConfigWorkerPool(), worker_pool_file_positional=str(path))
        assert run.exit_code == ExitCode.FAILURE
        assert f"'{path}' has no 'provisionedProperties' property" in run.err

    def test_maintain_instance_count_is_set_false(self, run, wp_file):
        path = wp_file({"targetInstanceCount": 1, "maintainInstanceCount": True}, {})
        document = _provision_dry_run(run, path)
        assert document["requirementTemplateUsage"]["maintainInstanceCount"] is False
        assert "will be set to 'false'" in run.err

    def test_a_batch_size_the_specification_exceeds_is_explained(self, run, wp_file):
        path = wp_file({"targetInstanceCount": 1}, {"maxNodes": 10})
        _provision_dry_run(
            run, path, config_wp=ConfigWorkerPool(compute_requirement_batch_size=4)
        )
        assert "provisioned as a single Worker Pool" in run.err

    def test_batches_provisioned_before_a_failure_are_reported(self, run):
        client = MagicMock()
        client.worker_pool_client.provision_worker_pool.side_effect = [
            MagicMock(id="ydid:wrkrpool:000000:1", name="wp-1"),
            HTTPError("500", response=_response(500)),
        ]
        out, _ = run(
            yd_provision,
            ConfigWorkerPool(
                template_id=CRT_ID,
                target_instance_count=3,
                max_nodes=3,
                compute_requirement_batch_size=1,
            ),
            client=client,
        )
        assert run.exit_code == ExitCode.PLATFORM
        assert (
            "1 of 3 Worker Pools were provisioned before the failure, and are still"
            " running: ydid:wrkrpool:000000:1"
        ) in out + run.err


# Three batches of one, for each command: its module, its configuration, the
# client method provisioning a batch, the ID the first batch gets, and whether
# it takes '-a'
_BATCHED = {
    "provision": (
        yd_provision,
        {
            "template_id": CRT_ID,
            "target_instance_count": 3,
            "max_nodes": 3,
            "compute_requirement_batch_size": 1,
        },
        "worker_pool_client.provision_worker_pool",
        "ydid:wrkrpool:000000:1",
        True,
    ),
    "instantiate": (
        yd_instantiate,
        {
            "template_id": CRT_ID,
            "target_instance_count": 3,
            "compute_requirement_batch_size": 1,
        },
        "compute_client.provision_compute_requirement_template",
        "ydid:compreq:000000:1",
        False,
    ),
}


@pytest.mark.parametrize("command", list(_BATCHED))
class TestFollowingAfterAPartialFailure:
    """
    With '--follow', what a batched provision created before a later batch
    failed is followed, as a whole provision's would be, and the command then
    exits with the failure's own code; a session failure, which following
    would meet again, is not followed.
    """

    def _run(self, run, command, failure, first_fails=False, **args):
        module, config, method, first_id, _ = _BATCHED[command]
        client = MagicMock()
        effects = [failure] if first_fails else [MagicMock(id=first_id), failure]
        client_part, _, name = method.rpartition(".")
        getattr(getattr(client, client_part), name).side_effect = effects
        return run(module, ConfigWorkerPool(**config), client=client, **args)

    def _follow(self, monkeypatch, effect=None):
        followed: list = []

        def follow(_ctx, ids, auto_cr=False, **_k):
            followed.append((ids, auto_cr))
            if effect is not None:
                raise effect

        monkeypatch.setattr(follow_utils_module, "follow_ids", follow)
        return followed

    @staticmethod
    def _500():
        return HTTPError("500", response=_response(500))

    @pytest.mark.parametrize("auto_cr", [False, True])
    def test_those_provisioned_are_followed(self, run, monkeypatch, command, auto_cr):
        _, _, _, first_id, takes_auto_cr = _BATCHED[command]
        followed = self._follow(monkeypatch)
        errors: list[str] = []
        error = follow_utils_module.print_error

        def print_error(message, *a, **k):
            # Printed, and noted with what had been followed by then
            errors.append(f"{message} after {len(followed)} followed")
            error(message, *a, **k)

        monkeypatch.setattr(follow_utils_module, "print_error", print_error)
        self._run(run, command, self._500(), follow=True, auto_cr=auto_cr)
        assert followed == [([first_id], auto_cr and takes_auto_cr)]
        assert run.exit_code == ExitCode.PLATFORM
        # The failure is said once, before following, and not again
        assert "500 after 0 followed" in errors
        assert run.err.count("ERROR : 500") == 1

    def test_an_interrupted_follow_still_exits_with_the_failures_code(
        self, run, monkeypatch, command
    ):
        self._follow(monkeypatch, effect=KeyboardInterrupt())
        self._run(run, command, self._500(), follow=True)
        assert run.exit_code == ExitCode.PLATFORM

    def test_a_session_failure_is_not_followed(self, run, monkeypatch, command):
        followed = self._follow(monkeypatch)
        self._run(run, command, HTTPError("401", response=_response(401)), follow=True)
        assert followed == []
        assert run.exit_code == ExitCode.AUTHENTICATION

    def test_nothing_is_followed_without_follow(self, run, monkeypatch, command):
        followed = self._follow(monkeypatch)
        self._run(run, command, self._500())
        assert followed == []
        assert run.exit_code == ExitCode.PLATFORM

    def test_nothing_is_followed_when_the_first_batch_fails(
        self, run, monkeypatch, command
    ):
        followed = self._follow(monkeypatch)
        self._run(run, command, self._500(), first_fails=True, follow=True)
        assert followed == []
        assert run.exit_code == ExitCode.PLATFORM


class TestProvisionReport:
    @pytest.fixture(autouse=True)
    def printed(self, monkeypatch):
        printed = MagicMock()
        monkeypatch.setattr(
            provision_utils_module, "print_compute_template_test_result", printed
        )
        return printed

    def test_a_toml_pool_is_tested_not_provisioned(self, run, printed):
        client = MagicMock()
        out, _ = run(
            yd_provision,
            ConfigWorkerPool(template_id=CRT_ID, target_instance_count=2, max_nodes=2),
            client=client,
            report=True,
        )
        assert run.exit_code == ExitCode.SUCCESS
        (usage,), _ = client.compute_client.test_compute_requirement_template.call_args
        assert (usage.templateId, usage.targetInstanceCount) == (CRT_ID, 2)
        assert usage.maintainInstanceCount is False
        printed.assert_called_once()
        client.worker_pool_client.provision_worker_pool.assert_not_called()
        assert "Provisioning" not in out

    def test_a_json_specification_is_tested_not_provisioned(
        self, run, wp_file, printed
    ):
        client = MagicMock()
        run(
            yd_provision,
            ConfigWorkerPool(),
            client=client,
            report=True,
            worker_pool_file_positional=wp_file({"targetInstanceCount": 3}, {}),
        )
        assert run.exit_code == ExitCode.SUCCESS
        (usage,), _ = client.compute_client.test_compute_requirement_template.call_args
        assert (usage.templateId, usage.targetInstanceCount) == (CRT_ID, 3)
        printed.assert_called_once()
        client.worker_pool_client.provision_worker_pool.assert_not_called()

    def test_a_batched_report_says_it_is_for_the_first_batch(self, run):
        client = MagicMock()
        out, _ = run(
            yd_provision,
            ConfigWorkerPool(
                template_id=CRT_ID,
                target_instance_count=50,
                max_nodes=50,
                compute_requirement_batch_size=20,
            ),
            client=client,
            report=True,
        )
        assert run.exit_code == ExitCode.SUCCESS
        assert client.compute_client.test_compute_requirement_template.call_count == 1
        assert (
            "The report is for the first of 3 Worker Pools, of 17 Nodes"
        ) in out + run.err

    def test_a_report_on_a_missing_template_exits_6(self, run):
        client = MagicMock()
        client.compute_client.test_compute_requirement_template.side_effect = HTTPError(
            "404", response=_response(404, '{"message": "Template gone"}')
        )
        run(
            yd_provision,
            ConfigWorkerPool(template_id=CRT_ID, target_instance_count=1, max_nodes=1),
            client=client,
            report=True,
        )
        assert run.exit_code == ExitCode.NOT_FOUND
        assert "Template gone" in run.err


# ---------------------------------------------------------------------------
# yd-instantiate: what is merged and reported
# ---------------------------------------------------------------------------


class TestAutoShutdown:
    """
    'autoShutdownTimeout' gives yd-instantiate's Compute Requirement its auto
    shutdown, in minutes, 0 disabling it; yd-provision ignores it, warning.
    """

    def _provisioned(self, run, config_wp: ConfigWorkerPool, **values):
        client = MagicMock()
        client.compute_client.provision_compute_requirement_template.return_value = (
            MagicMock(id="ydid:compreq:000000:1", name="cr")
        )
        run(yd_instantiate, config_wp, client=client, **values)
        assert run.exit_code == ExitCode.SUCCESS
        (usage,), _ = (
            client.compute_client.provision_compute_requirement_template.call_args
        )
        return usage

    def test_the_configuration_sets_it(self, run):
        usage = self._provisioned(
            run, ConfigWorkerPool(template_id=CRT_ID, auto_shutdown_timeout=90)
        )
        assert usage.autoShutdown == AutoShutdown(
            enabled=True, timeout=timedelta(minutes=90)
        )

    def test_zero_disables_it(self, run):
        usage = self._provisioned(
            run, ConfigWorkerPool(template_id=CRT_ID, auto_shutdown_timeout=0)
        )
        assert usage.autoShutdown == AutoShutdown(enabled=False)

    def test_unset_sends_none(self, run):
        usage = self._provisioned(run, ConfigWorkerPool(template_id=CRT_ID))
        assert usage.autoShutdown is None

    def test_a_specification_inherits_it(self, run, cr_file):
        usage = self._provisioned(
            run,
            ConfigWorkerPool(auto_shutdown_timeout=90),
            compute_requirement_file_positional=cr_file({}),
        )
        assert usage.autoShutdown == AutoShutdown(
            enabled=True, timeout=timedelta(minutes=90)
        )

    def test_a_specifications_own_wins(self, run, cr_file):
        usage = self._provisioned(
            run,
            ConfigWorkerPool(auto_shutdown_timeout=90),
            compute_requirement_file_positional=cr_file(
                {"autoShutdown": {"enabled": True, "timeout": "PT10M"}}
            ),
        )
        assert usage.autoShutdown == AutoShutdown(
            enabled=True, timeout=timedelta(minutes=10)
        )

    def test_a_dry_run_shows_it_as_a_specification_writes_it(self, run, cr_file):
        out, _ = run(
            yd_instantiate,
            ConfigWorkerPool(auto_shutdown_timeout=90),
            dry_run=True,
            json_output=True,
            compute_requirement_file_positional=cr_file({}),
        )
        assert json_loads(out)["autoShutdown"] == {
            "enabled": True,
            "timeout": "PT1H30M",
        }

    def test_provision_ignores_it_and_says_so(self, run):
        run(
            yd_provision,
            ConfigWorkerPool(template_id=CRT_ID, auto_shutdown_timeout=90),
            dry_run=True,
            json_output=True,
        )
        assert run.exit_code == ExitCode.SUCCESS
        assert "'autoShutdownTimeout' is ignored when creating a Worker Pool" in (
            run.err
        )


class TestInstantiateReporting:
    def _dry_run(self, run, path, config_wp=None, **values) -> dict:
        out, _ = run(
            yd_instantiate,
            config_wp or ConfigWorkerPool(),
            dry_run=True,
            json_output=True,
            compute_requirement_file_positional=path,
            **values,
        )
        return json_loads(out)

    def test_an_unset_toml_count_is_not_merged(self, run, cr_file):
        # The configuration's default, 0, is no count at all
        document = self._dry_run(run, cr_file({}))
        assert "targetInstanceCount" not in document

    def test_a_toml_count_that_is_set_is_merged(self, run, cr_file):
        document = self._dry_run(
            run,
            cr_file({}),
            ConfigWorkerPool(target_instance_count=3, target_instance_count_set=True),
        )
        assert document["targetInstanceCount"] == 3

    def test_no_template_id_anywhere_is_reported_as_such(self, run, tmp_path):
        path = tmp_path / "cr.json"
        path.write_text(json_dumps({"targetInstanceCount": 1}))
        run(
            yd_instantiate,
            ConfigWorkerPool(),
            compute_requirement_file_positional=str(path),
        )
        assert run.exit_code == ExitCode.FAILURE
        assert "No 'templateId' supplied" in run.err

    def test_merged_user_data_is_described_not_traced(self, run, cr_file):
        run(
            yd_instantiate,
            ConfigWorkerPool(user_data_files=["a.sh", "b.sh"]),
            user_data=_UserData("export TOKEN=s3cret\n"),
            dry_run=True,
            debug=True,
            compute_requirement_file_positional=cr_file({"targetInstanceCount": 1}),
        )
        (setting,) = [
            line for line in run.err.splitlines() if "Setting 'userData'" in line
        ]
        assert "from 'a.sh', 'b.sh' (20 characters)" in setting
        assert "s3cret" not in setting

    def test_batches_provisioned_before_a_failure_are_reported(self, run):
        client = MagicMock()
        client.compute_client.provision_compute_requirement_template.side_effect = [
            MagicMock(id="ydid:compreq:000000:1", name="cr-1"),
            HTTPError("500", response=_response(500)),
        ]
        out, _ = run(
            yd_instantiate,
            ConfigWorkerPool(
                template_id=CRT_ID,
                target_instance_count=3,
                compute_requirement_batch_size=1,
            ),
            client=client,
        )
        assert run.exit_code == ExitCode.PLATFORM
        assert (
            "1 of 3 Compute Requirements were provisioned before the failure, and"
            " are still running: ydid:compreq:000000:1"
        ) in out + run.err

    @pytest.mark.parametrize(
        ("body", "message"),
        [
            ('{"message": "Template gone"}', "Template gone"),
            ("<html>Not Found</html>", "Compute Requirement Template not found"),
        ],
    )
    def test_a_report_on_a_missing_template_exits_6(self, run, body, message):
        client = MagicMock()
        client.compute_client.test_compute_requirement_template.side_effect = HTTPError(
            "404", response=_response(404, body)
        )
        run(
            yd_instantiate,
            ConfigWorkerPool(template_id=CRT_ID, target_instance_count=1),
            client=client,
            report=True,
        )
        assert run.exit_code == ExitCode.NOT_FOUND
        assert message in run.err

    def test_a_batched_report_says_it_is_for_the_first_batch(self, run, monkeypatch):
        monkeypatch.setattr(
            provision_utils_module, "print_compute_template_test_result", lambda r: None
        )
        out, _ = run(
            yd_instantiate,
            ConfigWorkerPool(
                template_id=CRT_ID,
                target_instance_count=50,
                compute_requirement_batch_size=20,
            ),
            report=True,
        )
        assert run.exit_code == ExitCode.SUCCESS
        assert (
            "The report is for the first of 3 Compute Requirements, of 17 Instances"
        ) in out + run.err


class TestPropertyOverridesBeatTheSpecification:
    """
    '--property workerPool.<key>=<value>' (or computeRequirement.<key>)
    replaces the specification's own value, where the configuration's value
    otherwise only fills in one the specification lacks.
    """

    @staticmethod
    def _overriding(monkeypatch, module, *keys: str) -> None:
        monkeypatch.setattr(
            module,
            "worker_pool_property_overridden",
            lambda *toml_keys: any(key in keys for key in toml_keys),
        )

    def test_provision_takes_an_overridden_value(self, run, wp_file, monkeypatch):
        self._overriding(monkeypatch, yd_provision, "imagesId", "maxNodes")
        path = wp_file({"imagesId": "spec-image"}, {"maxNodes": 3, "workerTag": "w"})
        document = _provision_dry_run(
            run,
            path,
            ConfigWorkerPool(images_id="cli-image", max_nodes=5, max_nodes_set=True),
        )
        assert document["requirementTemplateUsage"]["imagesId"] == "cli-image"
        assert document["provisionedProperties"]["maxNodes"] == 5
        assert document["provisionedProperties"]["workerTag"] == "w"  # Not overridden

    def test_a_provisioning_priority_is_overridden(self, run, wp_file, monkeypatch):
        self._overriding(monkeypatch, yd_provision, "provisioningPriority")
        path = wp_file({}, {"provisioningPriority": 5})
        document = _provision_dry_run(
            run, path, ConfigWorkerPool(provisioning_priority=7)
        )
        assert document["provisionedProperties"]["provisioningPriority"] == 7

    def test_an_idle_timeout_is_overridden_by_its_toml_name(
        self, run, wp_file, monkeypatch
    ):
        self._overriding(monkeypatch, yd_provision, "idleNodeTimeout")
        path = wp_file({}, {"idleNodeShutdown": {"enabled": True, "timeout": "PT1M"}})
        document = _provision_dry_run(run, path, ConfigWorkerPool(idle_node_timeout=7))
        assert (
            document["provisionedProperties"]["idleNodeShutdown"]["timeout"] == "PT7M"
        )

    def test_instantiate_takes_an_overridden_value(self, run, cr_file, monkeypatch):
        self._overriding(monkeypatch, yd_instantiate, "imagesId")
        out, _ = run(
            yd_instantiate,
            ConfigWorkerPool(images_id="cli-image"),
            dry_run=True,
            json_output=True,
            compute_requirement_file_positional=cr_file({"imagesId": "spec-image"}),
        )
        assert json_loads(out)["imagesId"] == "cli-image"
