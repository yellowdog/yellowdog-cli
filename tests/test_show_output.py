"""
The shape of yd-show's output, and its exit status.

A branch of resolve_details() printing its own object without the JSON array's
indentation and separating commas would produce an array whose elements run
together without commas, which does not parse; a test asserting the arguments
handed to print_yd_object() rather than what comes out would not see it.

Also '--show-source-report' and '--show-exhaustion', the reports on a Compute
Requirement (or a Provisioned Worker Pool's) that follow it in the array.

These tests therefore parse the output. Resolution and printing are separate,
so the framing is applied in one place and cannot be forgotten in a branch --
but the guard is 'json.loads() succeeds', which holds however the code is
arranged.
"""

from json import loads
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from requests import HTTPError, Response

import yellowdog_cli.show as show_module
from yellowdog_cli.show import show_ydids
from yellowdog_cli.utils import output_settings, printing, results
from yellowdog_cli.utils.context import RunContext
from yellowdog_cli.utils.exit_codes import ExitCode
from yellowdog_cli.utils.ydid_utils import YDIDType

UUID = "98879b5a-9192-4a56-ad25-fc1330e49185"


def _ydid(type_token: str, suffix: str = "") -> str:
    return f"ydid:{type_token}:000000:{UUID}{suffix}"


class _Obj:
    """
    A stand-in for an SDK model object: the stubbed Json.dump() below returns
    its payload, and 'id' is what the Compute Source, Worker and Task Group
    branches match on when searching their parent.
    """

    def __init__(self, name: str, id: str | None = None):
        self.payload = {"name": name}
        self.id = id


class _StubJson:
    @staticmethod
    def dump(yd_object):
        # '--show-exhaustion' shows a dict holding SDK objects
        if isinstance(yd_object, dict):
            return {key: _StubJson.dump(value) for key, value in yd_object.items()}
        if isinstance(yd_object, list):
            return [_StubJson.dump(item) for item in yd_object]
        if isinstance(yd_object, _Obj):
            return yd_object.payload
        return yd_object


class _FakeConfiguredWorkerPool(_Obj):
    """
    Stands in for ConfiguredWorkerPool, which show.py isinstance()-checks.
    """


class _FakeProvisionedWorkerPool(_Obj):
    """
    Stands in for ProvisionedWorkerPool, likewise.
    """

    def __init__(self, name: str, compute_requirement_id: str):
        super().__init__(name)
        self.computeRequirementId = compute_requirement_id


def _args(**overrides) -> MagicMock:
    args = MagicMock()
    args.strip_ids = False
    args.hide_user_data = False
    args.substitute_ids = False
    args.show_token = False
    args.show_source_report = False
    args.show_exhaustion = False
    args.show_members = False
    args.resource_type = None
    args.output_file = None
    args.quiet = True  # Keep the status messages out of the parsed output
    args.json_output = False
    args.count_only = False
    args.no_format = True
    for key, value in overrides.items():
        setattr(args, key, value)
    return args


# ---------------------------------------------------------------------------
# One client setup per entity type: returns the YDID and the object to expect
# ---------------------------------------------------------------------------


def _compute_requirement(client: MagicMock) -> tuple[str, _Obj]:
    obj = _Obj("compute-requirement")
    client.compute_client.get_compute_requirement_by_id.return_value = obj
    return _ydid("compreq"), obj


def _compute_source(client: MagicMock) -> tuple[str, _Obj]:
    ydid = _ydid("compsrc", ":1")
    obj = _Obj("compute-source", id=ydid)
    client.compute_client.get_compute_requirement_by_id.return_value = MagicMock(
        provisionStrategy=MagicMock(sources=[_Obj("other", id="ydid:compsrc:x"), obj])
    )
    return ydid, obj


def _node(client: MagicMock) -> tuple[str, _Obj]:
    obj = _Obj("node")
    client.worker_pool_client.get_node_by_id.return_value = obj
    return _ydid("node"), obj


def _worker(client: MagicMock) -> tuple[str, _Obj]:
    ydid = _ydid("wrkr", ":1")
    obj = _Obj("worker", id=ydid)
    client.worker_pool_client.get_node_by_id.return_value = MagicMock(
        workers=[_Obj("other", id="ydid:wrkr:x"), obj]
    )
    return ydid, obj


def _work_requirement(client: MagicMock) -> tuple[str, _Obj]:
    obj = _Obj("work-requirement")
    client.work_client.get_work_requirement_by_id.return_value = obj
    return _ydid("workreq"), obj


def _task_group(client: MagicMock) -> tuple[str, _Obj]:
    ydid = _ydid("taskgrp", ":1")
    obj = _Obj("task-group", id=ydid)
    client.work_client.get_work_requirement_by_id.return_value = MagicMock(
        taskGroups=[_Obj("other", id="ydid:taskgrp:x"), obj]
    )
    return ydid, obj


def _task(client: MagicMock) -> tuple[str, _Obj]:
    obj = _Obj("task")
    client.work_client.get_task_by_id.return_value = obj
    return _ydid("task"), obj


def _image_group(client: MagicMock) -> tuple[str, _Obj]:
    obj = _Obj("image-group")
    client.images_client.get_image_group_by_id.return_value = obj
    return _ydid("imggrp"), obj


def _image(client: MagicMock) -> tuple[str, _Obj]:
    obj = _Obj("image")
    client.images_client.get_image.return_value = obj
    return _ydid("image"), obj


def _image_family(client: MagicMock) -> tuple[str, _Obj]:
    obj = _Obj("image-family")
    client.images_client.get_image_family_by_id.return_value = obj
    return _ydid("imgfam"), obj


def _worker_pool(client: MagicMock) -> tuple[str, _Obj]:
    obj = _Obj("worker-pool")
    client.worker_pool_client.get_worker_pool_by_id.return_value = obj
    return _ydid("wrkrpool"), obj


def _keyring(client: MagicMock) -> tuple[str, _Obj]:
    # Fetched by ID in one call; the deprecated find_all_keyrings() is never used
    obj = _Obj("keyring")
    client.keyring_client.get_keyring.return_value = obj
    client.keyring_client.find_all_keyrings.side_effect = AssertionError(
        "find_all_keyrings() is deprecated and must not be called"
    )
    return _ydid("keyring"), obj


# One setup per resolution branch, each shown in the array framing
SETUPS = [
    _compute_requirement,
    _compute_source,
    _node,
    _worker,
    _work_requirement,
    _task_group,
    _task,
    _image_group,
    _image,
    _image_family,
    _worker_pool,
    _keyring,
]


def _names(parsed) -> list[str]:
    """
    The 'name' of each object in the parsed output. Compared rather than the
    whole payload because several branches legitimately add a 'resource' field
    of their own; what is under test here is the framing around the objects.
    """
    return [item["name"] for item in (parsed if isinstance(parsed, list) else [parsed])]


# The warnings the last _run() printed
_WARNINGS: list[str] = []


def _run(
    ydids: list[str], client: MagicMock, args: MagicMock, capsys, many: bool = False
) -> tuple[int, str]:
    _WARNINGS.clear()
    ctx = RunContext(args=args, config=MagicMock(), client=client)
    with (
        patch.object(show_module, "ConfiguredWorkerPool", _FakeConfiguredWorkerPool),
        patch.object(show_module, "ProvisionedWorkerPool", _FakeProvisionedWorkerPool),
        patch.object(show_module, "print_warning", _WARNINGS.append),
        output_settings.configured(args),
        # printing.py imports Json where it uses it, from the SDK's module
        patch("yellowdog_client.common.json.Json", _StubJson),
        patch.object(show_module, "print_error"),
    ):
        failures = show_ydids(ctx, ydids, many=many)
    return failures, capsys.readouterr().out


# ---------------------------------------------------------------------------
# Every YellowDog ID type has a resolver
# ---------------------------------------------------------------------------


def test_every_ydid_type_has_a_resolver():
    assert set(show_module._RESOLVERS) == set(YDIDType)


# ---------------------------------------------------------------------------
# The array framing
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("setup", SETUPS, ids=lambda s: s.__name__.lstrip("_"))
def test_two_ids_of_one_type_produce_a_parseable_array(setup, capsys):
    client = MagicMock()
    ydid, obj = setup(client)

    failures, output = _run([ydid, ydid], client, _args(), capsys)

    assert failures == 0
    assert _names(loads(output)) == [obj.payload["name"], obj.payload["name"]]


@pytest.mark.parametrize("setup", SETUPS, ids=lambda s: s.__name__.lstrip("_"))
def test_one_id_produces_a_bare_object(setup, capsys):
    client = MagicMock()
    ydid, obj = setup(client)

    failures, output = _run([ydid], client, _args(), capsys)

    assert failures == 0
    parsed = loads(output)
    assert isinstance(parsed, dict)  # A bare object, not an array of one
    assert _names(parsed) == [obj.payload["name"]]


def test_a_pattern_matching_one_still_produces_an_array(capsys):
    # A name pattern asks for any number, so its shape never depends on how
    # many it matched
    client = MagicMock()
    ydid, obj = SETUPS[0](client)

    failures, output = _run([ydid], client, _args(), capsys, many=True)

    assert failures == 0
    parsed = loads(output)
    assert isinstance(parsed, list)
    assert _names(parsed[0]) == [obj.payload["name"]]


def test_mixed_types_produce_a_parseable_array(capsys):
    # The real mixed case: two different branches' objects in the same array
    client = MagicMock()
    family_id, family = _image_family(client)
    task_id, task = _task(client)

    failures, output = _run([family_id, task_id], client, _args(), capsys)

    assert failures == 0
    assert _names(loads(output)) == [family.payload["name"], task.payload["name"]]


def test_show_token_yields_an_array_from_a_single_id(capsys):
    # A Configured Worker Pool shown with '--show-token' is the one case where
    # a single ID produces two objects; concatenated, they would not parse
    client = MagicMock()
    pool = _FakeConfiguredWorkerPool("configured-pool")
    token = _Obj("token")
    client.worker_pool_client.get_worker_pool_by_id.return_value = pool
    client.worker_pool_client.get_configured_worker_pool_token_by_id.return_value = (
        token
    )

    failures, output = _run([_ydid("wrkrpool")], client, _args(show_token=True), capsys)

    assert failures == 0
    assert _names(loads(output)) == [pool.payload["name"], token.payload["name"]]


# ---------------------------------------------------------------------------
# '--show-source-report' and '--show-exhaustion'
# ---------------------------------------------------------------------------


def _diagnosable(client: MagicMock) -> tuple[str, _Obj, _Obj, _Obj]:
    """
    A Compute Requirement with a source report and one exhausted Allowance.
    """
    cr_id = _ydid("compreq")
    compute_requirement = _Obj("compute-requirement", id=cr_id)
    report = _Obj("source-report")
    notification = _Obj("allowance-a")
    client.compute_client.get_compute_requirement_by_id.return_value = (
        compute_requirement
    )
    compute = client.compute_client
    compute.get_best_compute_source_report_by_compute_requirement.return_value = report
    client.allowances_client.check_compute_requirement_exhaustion.return_value = [
        notification
    ]
    return cr_id, compute_requirement, report, notification


class TestDiagnostics:
    def test_the_source_report_follows_the_compute_requirement(self, capsys):
        client = MagicMock()
        cr_id, cr, report, _ = _diagnosable(client)
        failures, output = _run([cr_id], client, _args(show_source_report=True), capsys)
        assert failures == 0
        assert loads(output) == [cr.payload, report.payload]
        client.compute_client.get_best_compute_source_report_by_compute_requirement.assert_called_once_with(
            cr_id
        )
        client.allowances_client.check_compute_requirement_exhaustion.assert_not_called()

    def test_exhaustion_is_shown_as_one_object_naming_the_requirement(self, capsys):
        client = MagicMock()
        cr_id, cr, _, notification = _diagnosable(client)
        failures, output = _run([cr_id], client, _args(show_exhaustion=True), capsys)
        assert failures == 0
        assert loads(output) == [
            cr.payload,
            {
                "computeRequirementId": cr_id,
                "exhaustedAllowances": [notification.payload],
            },
        ]
        client.allowances_client.check_compute_requirement_exhaustion.assert_called_once_with(
            cr
        )

    def test_nothing_exhausted_is_an_empty_list(self, capsys):
        client = MagicMock()
        cr_id, _, _, _ = _diagnosable(client)
        client.allowances_client.check_compute_requirement_exhaustion.return_value = []
        _, output = _run([cr_id], client, _args(show_exhaustion=True), capsys)
        assert loads(output)[1]["exhaustedAllowances"] == []

    def test_both_in_order(self, capsys):
        client = MagicMock()
        cr_id, cr, report, _ = _diagnosable(client)
        _, output = _run(
            [cr_id],
            client,
            _args(show_source_report=True, show_exhaustion=True),
            capsys,
        )
        parsed = loads(output)
        assert parsed[:2] == [cr.payload, report.payload]
        assert parsed[2]["computeRequirementId"] == cr_id

    def test_a_provisioned_worker_pool_reports_on_its_compute_requirement(self, capsys):
        client = MagicMock()
        cr_id, _, report, _ = _diagnosable(client)
        pool = _FakeProvisionedWorkerPool("provisioned-pool", cr_id)
        client.worker_pool_client.get_worker_pool_by_id.return_value = pool
        failures, output = _run(
            [_ydid("wrkrpool")], client, _args(show_source_report=True), capsys
        )
        assert failures == 0
        assert loads(output) == [pool.payload, report.payload]
        client.compute_client.get_compute_requirement_by_id.assert_called_once_with(
            cr_id
        )

    def test_a_configured_worker_pool_is_warned_of(self, capsys):
        client = MagicMock()
        pool = _FakeConfiguredWorkerPool("configured-pool")
        client.worker_pool_client.get_worker_pool_by_id.return_value = pool
        failures, output = _run(
            [_ydid("wrkrpool")], client, _args(show_exhaustion=True), capsys
        )
        assert failures == 0
        assert loads(output)["name"] == "configured-pool"  # Alone: no reports
        assert "not a Provisioned Worker Pool" in _WARNINGS[0]
        client.allowances_client.check_compute_requirement_exhaustion.assert_not_called()

    def test_a_missing_report_is_warned_of_and_the_rest_shown(self, capsys):
        client = MagicMock()
        cr_id, cr, _, notification = _diagnosable(client)
        compute = client.compute_client
        compute.get_best_compute_source_report_by_compute_requirement.side_effect = (
            _http_error(404)
        )
        failures, output = _run(
            [cr_id],
            client,
            _args(show_source_report=True, show_exhaustion=True),
            capsys,
        )
        assert failures == 0
        assert loads(output)[0] == cr.payload
        assert loads(output)[1]["exhaustedAllowances"] == [notification.payload]
        assert "No source report" in _WARNINGS[0]

    def test_another_report_failure_fails_the_id(self, capsys):
        client = MagicMock()
        cr_id, _, _, _ = _diagnosable(client)
        compute = client.compute_client
        compute.get_best_compute_source_report_by_compute_requirement.side_effect = (
            _http_error(500)
        )
        exit_code, _ = _run([cr_id], client, _args(show_source_report=True), capsys)
        # Its one cause's code: the Platform's failure
        assert exit_code == ExitCode.PLATFORM

    def test_a_session_failure_stops_the_run(self, capsys):
        from yellowdog_cli.utils.exit_codes import ReportedFailure, classify

        client = MagicMock()
        cr_id, _, _, _ = _diagnosable(client)
        client.allowances_client.check_compute_requirement_exhaustion.side_effect = (
            _http_error(401)
        )
        with pytest.raises(ReportedFailure) as raised:
            _run([cr_id, cr_id], client, _args(show_exhaustion=True), capsys)
        assert classify(raised.value) == ExitCode.AUTHENTICATION


# ---------------------------------------------------------------------------
# '--show-members', and a User's groups
# ---------------------------------------------------------------------------

ROLE_ID = "ydid:role:6357e440-eb8d-44f4-8c0c-0b58fb535312"  # As the Platform gives it


def _member(id_: str, name: str, **extra) -> SimpleNamespace:
    return SimpleNamespace(id=id_, name=name, **extra)


class TestMembers:
    def test_a_groups_users_and_applications_follow_it(self, capsys):
        client = MagicMock()
        group_id = _ydid("group")
        group = _Obj("my-group")
        client.account_client.get_group.return_value = group
        client.account_client.get_group_users.return_value.list_all.return_value = [
            _member("ydid:user:1", "Alan Parry", username="alan"),
            _member("ydid:user:2", "Alan Parry"),  # External: no username
        ]
        applications = client.account_client.get_group_applications.return_value
        applications.list_all.return_value = [_member("ydid:app:1", "yd-demo")]

        failures, output = _run([group_id], client, _args(show_members=True), capsys)

        assert failures == 0
        parsed = loads(output)
        assert parsed[0]["name"] == "my-group"
        assert parsed[1] == {
            "groupId": group_id,
            "users": [
                {"id": "ydid:user:1", "username": "alan", "name": "Alan Parry"},
                {"id": "ydid:user:2", "username": None, "name": "Alan Parry"},
            ],
            "applications": [{"id": "ydid:app:1", "name": "yd-demo"}],
        }

    def test_a_group_with_no_members(self, capsys):
        client = MagicMock()
        client.account_client.get_group.return_value = _Obj("empty")
        client.account_client.get_group_users.return_value.list_all.return_value = []
        applications = client.account_client.get_group_applications.return_value
        applications.list_all.return_value = []
        _, output = _run([_ydid("group")], client, _args(show_members=True), capsys)
        assert loads(output)[1]["users"] == []
        assert loads(output)[1]["applications"] == []

    def test_the_groups_holding_a_role_follow_it(self, capsys):
        client = MagicMock()
        client.account_client.get_role.return_value = _Obj("work-manager")
        groups = client.account_client.get_role_groups.return_value
        groups.list_all.return_value = [_member("ydid:group:1", "raydog")]

        failures, output = _run([ROLE_ID], client, _args(show_members=True), capsys)

        assert failures == 0
        assert loads(output)[1] == {
            "roleId": ROLE_ID,
            "groups": [{"id": "ydid:group:1", "name": "raydog"}],
        }

    def test_without_the_option_nothing_is_looked_up(self, capsys):
        client = MagicMock()
        client.account_client.get_group.return_value = _Obj("my-group")
        _, output = _run([_ydid("group")], client, _args(), capsys)
        assert loads(output)["name"] == "my-group"
        client.account_client.get_group_users.assert_not_called()

    def test_a_session_failure_stops_the_run(self, capsys):
        from yellowdog_cli.utils.exit_codes import ReportedFailure, classify

        client = MagicMock()
        client.account_client.get_role.return_value = _Obj("work-manager")
        client.account_client.get_role_groups.side_effect = _http_error(401)
        with pytest.raises(ReportedFailure) as raised:
            _run([ROLE_ID, ROLE_ID], client, _args(show_members=True), capsys)
        assert classify(raised.value) == ExitCode.AUTHENTICATION

    def test_a_user_is_shown_with_its_groups(self, capsys):
        client = MagicMock()
        client.account_client.get_user.return_value = _Obj("alice")
        client.account_client.get_user_groups.return_value.list_all.return_value = [
            _member("ydid:group:1", "administrators")
        ]
        _, output = _run([_ydid("user")], client, _args(), capsys)
        assert loads(output)["groups"] == ["administrators"]

    def _application_with_keyrings(self, client: MagicMock, app_id: str) -> None:
        application = _Obj("render-app")
        application.name = "render-app"  # type: ignore[attr-defined]
        client.account_client.get_application.return_value = application
        client.account_client.get_application_groups.return_value.list_all.return_value = []
        accessor = lambda accessor_type, accessor_id: SimpleNamespace(  # noqa: E731
            accessorType=accessor_type, accessorId=accessor_id, accessorName="x"
        )
        held = {
            "render-keys": [accessor("Application", app_id)],
            "admin-keys": [accessor("Application", "ydid:app:000000:other")],
            "aws-keys": [accessor("User", app_id), accessor("Application", app_id)],
        }
        keyrings = client.keyring_client
        keyrings.find_all_keyrings.return_value = [
            SimpleNamespace(id=f"kid-{name}", name=name) for name in held
        ]
        keyrings.get_keyring.side_effect = lambda kid: SimpleNamespace(
            name=kid.removeprefix("kid-"), accessors=held[kid.removeprefix("kid-")]
        )

    def test_an_application_is_shown_with_its_keyrings(self, capsys):
        client = MagicMock()
        app_id = _ydid("app")
        self._application_with_keyrings(client, app_id)
        _, output = _run([app_id], client, _args(), capsys)
        assert loads(output)["keyrings"] == ["aws-keys", "render-keys"]

    def test_another_applications_keyrings_are_shown_with_their_limit(self, capsys):
        client = MagicMock()
        app_id = _ydid("app")
        self._application_with_keyrings(client, app_id)
        client.application_client.get_application_details.return_value = (
            SimpleNamespace(id="ydid:app:000000:self", name="exporter")
        )
        _run([app_id], client, _args(), capsys)
        assert any(
            "only the Keyrings Application 'exporter' can also access" in warning
            for warning in _WARNINGS
        )

    def test_its_own_applications_keyrings_are_shown_without_a_limit(self, capsys):
        client = MagicMock()
        app_id = _ydid("app")
        self._application_with_keyrings(client, app_id)
        client.application_client.get_application_details.return_value = (
            SimpleNamespace(id=app_id, name="render-app")
        )
        _run([app_id], client, _args(), capsys)
        assert not any("only the Keyrings" in warning for warning in _WARNINGS)

    def test_an_application_whose_keyrings_cannot_be_read_is_shown_without(
        self, capsys
    ):
        client = MagicMock()
        app_id = _ydid("app")
        self._application_with_keyrings(client, app_id)
        client.keyring_client.find_all_keyrings.side_effect = _http_error(403)
        failures, output = _run([app_id], client, _args(), capsys)
        assert failures == 0
        assert "keyrings" not in loads(output)
        assert any("Keyrings" in warning for warning in _WARNINGS)


# ---------------------------------------------------------------------------
# Failures
# ---------------------------------------------------------------------------


class TestFailures:
    def test_an_unresolvable_id_is_counted(self, capsys):
        failures, _ = _run(["not-a-ydid"], MagicMock(), _args(), capsys)
        assert failures == 1

    def test_a_failure_among_several_still_leaves_a_parseable_array(self, capsys):
        client = MagicMock()
        ydid, obj = _task(client)

        failures, output = _run([ydid, "not-a-ydid"], client, _args(), capsys)

        assert failures == 1
        # An array, not a bare object: the shape follows what was asked for,
        # not how much of it succeeded
        parsed = loads(output)
        assert isinstance(parsed, list)
        assert _names(parsed) == [obj.payload["name"]]

    def test_a_trailing_failure_leaves_no_trailing_comma(self, capsys):
        # The last ID failing is the case a streaming 'comma unless last index'
        # cannot get right
        client = MagicMock()
        ydid, obj = _node(client)

        failures, output = _run([ydid, ydid, "not-a-ydid"], client, _args(), capsys)

        assert failures == 1
        assert _names(loads(output)) == [obj.payload["name"], obj.payload["name"]]

    def test_every_id_failing_leaves_an_empty_array(self, capsys):
        exit_code, output = _run(
            ["not-a-ydid", "also-not"], MagicMock(), _args(), capsys
        )
        assert exit_code == ExitCode.FAILURE
        assert loads(output) == []


class TestJsonOption:
    """
    Under '--json' the output is the one document on stdout, the status
    messages left out: the '--json' flush adds nothing after it, even where
    the array holds nothing.
    """

    @pytest.fixture(autouse=True)
    def _fresh_results(self):
        results.reset_results()
        yield
        results.reset_results()

    def _shown(self, ydids: list[str], client: MagicMock, capsys) -> tuple[int, str]:
        args = _args(quiet=False, json_output=True)
        exit_code, output = _run(ydids, client, args, capsys)
        with output_settings.configured(args):
            results.flush_results()
        return exit_code, output + capsys.readouterr().out

    def test_one_id_is_its_object_alone(self, capsys):
        client = MagicMock()
        ydid, obj = _node(client)
        exit_code, output = self._shown([ydid], client, capsys)
        assert exit_code == ExitCode.SUCCESS
        assert _names(loads(output)) == [obj.payload["name"]]

    def test_every_id_failing_leaves_one_empty_array(self, capsys):
        exit_code, output = self._shown(["not-a-ydid", "also-not"], MagicMock(), capsys)
        assert exit_code == ExitCode.FAILURE
        assert loads(output) == []


# ---------------------------------------------------------------------------
# Exit codes, and the IDs not attempted after a session failure
# ---------------------------------------------------------------------------


def _http_error(status_code: int) -> HTTPError:
    response = Response()
    response.status_code = status_code
    return HTTPError(f"{status_code} Client Error", response=response)


class TestExitCodes:
    def test_every_failure_a_not_found_exits_6(self, capsys):
        client = MagicMock()
        client.work_client.get_task_by_id.side_effect = _http_error(404)
        exit_code, output = _run(
            [_ydid("task"), _ydid("task")], client, _args(), capsys
        )
        assert exit_code == ExitCode.NOT_FOUND
        assert loads(output) == []

    def test_a_not_found_among_other_failures_exits_1(self, capsys):
        client = MagicMock()
        client.work_client.get_task_by_id.side_effect = _http_error(404)
        exit_code, _ = _run([_ydid("task"), "not-a-ydid"], client, _args(), capsys)
        assert exit_code == ExitCode.FAILURE

    def test_every_failure_a_missing_permission_exits_5(self, capsys):
        # A Task in a namespace the Application cannot read
        client = MagicMock()
        client.work_client.get_task_by_id.side_effect = _http_error(403)
        exit_code, output = _run([_ydid("task")], client, _args(), capsys)
        assert exit_code == ExitCode.PERMISSION
        assert output.strip() == ""

    def test_a_missing_permission_and_a_not_found_exit_1(self, capsys):
        client = MagicMock()
        client.work_client.get_task_by_id.side_effect = [
            _http_error(403),
            _http_error(404),
        ]
        exit_code, _ = _run([_ydid("task"), _ydid("task")], client, _args(), capsys)
        assert exit_code == ExitCode.FAILURE

    def test_a_not_found_found_by_search_counts_as_not_found(self, capsys):
        # A Task Group absent from its (existing) Work Requirement
        client = MagicMock()
        client.work_client.get_work_requirement_by_id.return_value = SimpleNamespace(
            taskGroups=[]
        )
        tg = "ydid:taskgrp:000000:aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa:1"
        exit_code, _ = _run([tg], client, _args(), capsys)
        assert exit_code == ExitCode.NOT_FOUND

    def test_a_session_failure_stops_and_keeps_what_was_shown(self, capsys):
        from yellowdog_cli.utils.exit_codes import ReportedFailure, classify

        client = MagicMock()
        ydid, obj = _task(client)
        node = _ydid("node")
        client.worker_pool_client.get_node_by_id.side_effect = _http_error(401)
        with pytest.raises(ReportedFailure) as raised:
            _run([ydid, node, _ydid("node"), _ydid("node")], client, _args(), capsys)
        assert classify(raised.value) == ExitCode.AUTHENTICATION
        # The one shown is still printed, as the array the request asked for
        assert _names(loads(capsys.readouterr().out)) == [obj.payload["name"]]
        assert client.worker_pool_client.get_node_by_id.call_count == 1


class TestCommandLine:
    def test_an_id_is_required(self, capsys):
        from yellowdog_cli.utils.args import CLIParser

        with pytest.raises(SystemExit) as raised:
            CLIParser(command="yd-show", argv=[])
        assert raised.value.code == 2

    def test_substitute_ids_needs_an_id_it_applies_to(self, capsys):
        from yellowdog_cli.utils.args import CLIParser

        with pytest.raises(SystemExit) as raised:
            CLIParser(command="yd-show", argv=["-U", _ydid("task")])
        assert raised.value.code == 2
        assert "--substitute-ids applies only to" in capsys.readouterr().err
        CLIParser(command="yd-show", argv=["-U", _ydid("task"), _ydid("allow")])

    @pytest.mark.parametrize("flag", ["--show-source-report", "--show-exhaustion"])
    def test_a_diagnostic_needs_an_id_it_applies_to(self, flag, capsys):
        from yellowdog_cli.utils.args import CLIParser

        with pytest.raises(SystemExit) as raised:
            CLIParser(command="yd-show", argv=[flag, _ydid("task")])
        assert raised.value.code == 2
        assert f"{flag} applies only to" in capsys.readouterr().err
        CLIParser(command="yd-show", argv=[flag, _ydid("task"), _ydid("compreq")])
        CLIParser(command="yd-show", argv=[flag, _ydid("wrkrpool")])

    def test_show_members_needs_a_group_or_role_id(self, capsys):
        from yellowdog_cli.utils.args import CLIParser

        with pytest.raises(SystemExit) as raised:
            CLIParser(command="yd-show", argv=["--show-members", _ydid("task")])
        assert raised.value.code == 2
        assert "--show-members applies only to" in capsys.readouterr().err
        CLIParser(command="yd-show", argv=["--show-members", ROLE_ID])
        CLIParser(command="yd-show", argv=["--show-members", _ydid("group")])

    def test_tag_is_not_an_option(self, capsys):
        from yellowdog_cli.utils.args import CLIParser

        with pytest.raises(SystemExit):
            CLIParser(command="yd-show", argv=["-t", "tag", _ydid("task")])

    def test_namespace_is_where_a_name_is_looked_up(self):
        # Of no use with IDs alone, but accepted: a noun verb's names, and
        # --type's, are looked up in it
        from yellowdog_cli.utils.args import CLIParser

        CLIParser(command="yd-show", argv=["-n", "ns", _ydid("task")])


# ---------------------------------------------------------------------------
# '--hide-user-data'
# ---------------------------------------------------------------------------


def test_hide_user_data_summarises_a_compute_source_template(tmp_path, capsys):
    script = "#!/bin/sh\necho one\n"
    summary = "<user data: 19 characters, 2 lines>"
    client = MagicMock()
    obj = _Obj("cst")
    obj.payload["source"] = {"userData": script}
    client.compute_client.get_compute_source_template.return_value = obj
    output_file = tmp_path / "cst.json"

    failures, output = _run(
        [_ydid("cst")],
        client,
        _args(hide_user_data=True, output_file=str(output_file)),
        capsys,
    )

    assert failures == 0
    assert output == ""  # The details go to the file instead
    written = loads(output_file.read_text(encoding="utf-8"))
    assert written["source"]["userData"] == summary


@pytest.mark.parametrize("count", [1, 2])
def test_a_jsonnet_output_file_evaluates_to_what_json_shows(tmp_path, capsys, count):
    # '--json' puts the document on stdout as well as in the file
    _jsonnet = pytest.importorskip("_jsonnet")
    client = MagicMock()
    ydid, _ = _node(client)
    output_file = tmp_path / "nodes.jsonnet"

    failures, output = _run(
        [ydid] * count,
        client,
        _args(output_file=str(output_file), json_output=True),
        capsys,
    )

    assert failures == 0
    written = output_file.read_text(encoding="utf-8")
    assert '"name"' not in written  # The Jsonnet style: keys unquoted
    evaluated = loads(_jsonnet.evaluate_snippet(str(output_file), written))
    assert evaluated == loads(output)


@pytest.mark.parametrize("count", [1, 2])
def test_an_output_file_takes_the_details_from_stdout(tmp_path, capsys, count):
    client = MagicMock()
    ydid, obj = _node(client)
    output_file = tmp_path / "nodes.json"
    args = _args(output_file=str(output_file))

    with patch.object(printing, "print_info") as print_info:
        failures, output = _run([ydid] * count, client, args, capsys)

    assert failures == 0
    assert output == ""
    written = loads(output_file.read_text(encoding="utf-8"))
    assert _names(written) == [obj.payload["name"]] * count
    noun = "item" if count == 1 else "items"
    print_info.assert_called_once_with(f"Wrote {count} {noun} to '{output_file}'")


# ---------------------------------------------------------------------------
# A resource shown by name: '--type <type> <name>'
# ---------------------------------------------------------------------------


class TestByName:
    def test_a_name_is_shown_as_its_id_is(self, capsys):
        client = MagicMock()
        ydid, obj = _keyring(client)
        client.keyring_client.get_keyrings.return_value.list_all.return_value = [
            SimpleNamespace(name="team-keys", id=ydid)
        ]
        code, out = _run(["team-keys"], client, _args(resource_type="Keyring"), capsys)
        assert code == 0
        assert _names(loads(out)) == [obj.payload["name"]]
        client.keyring_client.get_keyring.assert_called_once()

    def test_names_and_ids_are_shown_together(self, capsys):
        client = MagicMock()
        ydid, _ = _keyring(client)
        client.keyring_client.get_keyrings.return_value.list_all.return_value = [
            SimpleNamespace(name="team-keys", id=ydid)
        ]
        code, out = _run(
            ["team-keys", ydid], client, _args(resource_type="Keyring"), capsys
        )
        assert code == 0
        assert _names(loads(out)) == ["keyring", "keyring"]

    def test_a_name_that_names_nothing_is_not_found(self, capsys):
        client = MagicMock()
        ydid, _ = _keyring(client)
        client.keyring_client.get_keyrings.return_value.list_all.return_value = []
        code, out = _run(
            ["nothing", ydid], client, _args(resource_type="Keyring"), capsys
        )
        assert code == ExitCode.NOT_FOUND
        assert _names(loads(out)) == ["keyring"]

    @pytest.mark.parametrize(
        "resource_type, lookup, expected_call",
        [
            (
                "ComputeSourceTemplate",
                "get_compute_source_template_id_by_name",
                ("other/t", "ns"),
            ),
            (
                "ComputeRequirementTemplate",
                "get_compute_requirement_template_id_by_name",
                ("other/t", "ns"),
            ),
            ("ConfiguredWorkerPool", "get_worker_pool_id_by_name", ("other/t", "ns")),
            ("Group", "get_group_id_by_name", ("other/t",)),
            ("Application", "get_application_id_by_name", ("other/t",)),
        ],
    )
    def test_each_type_is_found_by_its_lookup(
        self, monkeypatch, resource_type, lookup, expected_call
    ):
        calls = []
        monkeypatch.setattr(
            show_module,
            lookup,
            lambda client, *args: calls.append(args) or "ydid:x:000000:" + UUID,
        )
        ctx = RunContext(
            args=_args(resource_type=resource_type),
            config=SimpleNamespace(namespace="ns"),
            client=MagicMock(),
        )
        assert show_module._id_for_name(ctx, resource_type, "other/t") == (
            "ydid:x:000000:" + UUID
        )
        assert calls == [expected_call]

    def test_an_image_family_is_found_in_its_namespace(self):
        client = MagicMock()
        client.images_client.get_image_family_by_name.return_value = SimpleNamespace(
            id="ydid:imgfam:000000:" + UUID
        )
        ctx = RunContext(
            args=_args(), config=SimpleNamespace(namespace="ns"), client=client
        )
        assert show_module._id_for_name(ctx, "MachineImageFamily", "fam") == (
            "ydid:imgfam:000000:" + UUID
        )
        client.images_client.get_image_family_by_name.assert_called_once_with(
            namespace="ns", family_name="fam"
        )

    def test_an_image_group_is_found_by_its_path(self):
        client = MagicMock()
        client.images_client.get_image_group_by_name.return_value = SimpleNamespace(
            id="ydid:imggrp:000000:" + UUID
        )
        ctx = RunContext(
            args=_args(), config=SimpleNamespace(namespace="ns"), client=client
        )
        assert show_module._id_for_name(ctx, "MachineImageGroup", "fam/g") == (
            "ydid:imggrp:000000:" + UUID
        )
        client.images_client.get_image_group_by_name.assert_called_once_with(
            namespace="ns", family_name="fam", group_name="g"
        )

    def test_an_image_is_found_in_its_group_by_its_path(self):
        client = MagicMock()
        client.images_client.get_image_group_by_name.return_value = SimpleNamespace(
            images=[
                SimpleNamespace(id="ydid:image:000000:other", name="j"),
                SimpleNamespace(id="ydid:image:000000:" + UUID, name="i"),
            ]
        )
        ctx = RunContext(
            args=_args(), config=SimpleNamespace(namespace="ns"), client=client
        )
        assert show_module._id_for_name(ctx, "MachineImage", "other/fam/g/i") == (
            "ydid:image:000000:" + UUID
        )
        client.images_client.get_image_group_by_name.assert_called_once_with(
            namespace="other", family_name="fam", group_name="g"
        )

    @pytest.mark.parametrize(
        "resource_type, name",
        [("MachineImageGroup", "fam/g"), ("MachineImage", "fam/g/i")],
    )
    def test_an_image_group_or_image_not_found_is_none(self, resource_type, name):
        client = MagicMock()
        response = MagicMock(status_code=404)
        client.images_client.get_image_group_by_name.side_effect = HTTPError(
            response=response
        )
        ctx = RunContext(
            args=_args(), config=SimpleNamespace(namespace="ns"), client=client
        )
        assert show_module._id_for_name(ctx, resource_type, name) is None

    def test_a_user_is_found_by_name_or_username(self, monkeypatch):
        monkeypatch.setattr(
            show_module,
            "get_user_by_name_or_id",
            lambda client, name: SimpleNamespace(id="ydid:user:000000:" + UUID),
        )
        ctx = RunContext(
            args=_args(), config=SimpleNamespace(namespace="ns"), client=None
        )
        assert show_module._id_for_name(ctx, "InternalUser", "someone") == (
            "ydid:user:000000:" + UUID
        )

    def test_an_ambiguous_name_fails_that_name_alone(self, capsys, monkeypatch):
        from yellowdog_cli.utils.entity_utils import AmbiguousNameError

        def ambiguous(client, name, namespace):
            raise AmbiguousNameError("two")

        monkeypatch.setattr(
            show_module, "get_compute_requirement_template_id_by_name", ambiguous
        )
        client = MagicMock()
        code, out = _run(
            ["t"], client, _args(resource_type="ComputeRequirementTemplate"), capsys
        )
        assert code == ExitCode.FAILURE
        assert out.strip() == ""


class TestWithoutId:
    """
    The resource types with no ID to show, found by name: a Namespace, a
    Namespace Policy (by its namespace), an Attribute Definition, and a
    Credential as 'keyring/credential'; shown as 'yd resource list --details'
    shows them, with 'resource' added.
    """

    def test_a_namespace(self, capsys):
        client = MagicMock()
        dev, other = _Obj("dev"), _Obj("dev-team")
        dev.namespace, other.namespace = "dev", "dev-team"
        client.namespaces_client.get_namespaces.return_value.list_all.return_value = [
            other,
            dev,
        ]
        code, out = _run(["dev"], client, _args(resource_type="Namespace"), capsys)
        assert code == 0
        assert loads(out) == {"name": "dev", "resource": "Namespace"}

    def test_a_namespace_policy(self, capsys):
        client = MagicMock()
        client.namespaces_client.get_namespace_policy.return_value = _Obj("policy")
        code, out = _run(
            ["dev"], client, _args(resource_type="NamespacePolicy"), capsys
        )
        assert code == 0
        assert loads(out) == {"name": "policy", "resource": "NamespacePolicy"}
        client.namespaces_client.get_namespace_policy.assert_called_once_with(
            namespace="dev"
        )

    def test_a_namespace_policy_not_there_is_not_found(self, capsys):
        response = Response()
        response.status_code = 404
        client = MagicMock()
        client.namespaces_client.get_namespace_policy.side_effect = HTTPError(
            response=response
        )
        code, _ = _run(["dev"], client, _args(resource_type="NamespacePolicy"), capsys)
        assert code == ExitCode.NOT_FOUND

    @pytest.mark.parametrize(
        "resource_type, found",
        [("StringAttributeDefinition", True), ("NumericAttributeDefinition", False)],
    )
    def test_an_attribute_definition_of_its_type(
        self, monkeypatch, capsys, resource_type, found
    ):
        monkeypatch.setattr(
            show_module,
            "get_user_attribute_definitions",
            lambda config: [
                {"name": "gpu", "type": "co.yellowdog.StringAttributeDefinition"},
                {"name": "other", "type": "co.yellowdog.StringAttributeDefinition"},
            ],
        )
        code, out = _run(
            ["gpu"], MagicMock(), _args(resource_type=resource_type), capsys
        )
        if found:
            assert code == 0
            assert loads(out) == {
                "name": "gpu",
                "type": "co.yellowdog.StringAttributeDefinition",
                "resource": "StringAttributeDefinition",
            }
        else:
            assert code == ExitCode.NOT_FOUND

    @pytest.mark.parametrize(
        "target, keyring_found, shown",
        [("kr/aws", True, True), ("kr/gcp", True, False), ("nokr/aws", False, False)],
    )
    def test_a_credential_in_its_keyring(
        self, monkeypatch, capsys, target, keyring_found, shown
    ):
        credential = _Obj("aws")
        credential.name = "aws"
        client = MagicMock()
        client.keyring_client.get_keyring.return_value = SimpleNamespace(
            credentials=[credential]
        )
        monkeypatch.setattr(
            show_module,
            "get_keyring_summary_by_name",
            lambda client, name: (
                SimpleNamespace(id="ydid:keyring:000000:" + UUID)
                if keyring_found and name == "kr"
                else None
            ),
        )
        code, out = _run([target], client, _args(resource_type="Credential"), capsys)
        if shown:
            assert code == 0
            assert loads(out) == {
                "name": "aws",
                "resource": "Credential",
                "keyringName": "kr",
            }
        else:
            assert code == ExitCode.NOT_FOUND
