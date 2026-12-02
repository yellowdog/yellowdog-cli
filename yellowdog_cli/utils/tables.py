"""
Tables: one builder per entity type (headers and rows for tabulate), the
numbered listing and sort order interactive selection and yd-list use, and
printing a table (print_table_core(), plain under '--no-format' or for a
very long table). printing.py holds the message, JSON and object printing
these build on.
"""

from __future__ import annotations

import textwrap
from collections.abc import Callable, Sequence
from functools import cache
from typing import TYPE_CHECKING, Any, TypeVar

from rich.markup import escape
from tabulate import tabulate

from yellowdog_cli.utils.cloudwizard.aws_types import AWSAvailabilityZone
from yellowdog_cli.utils.output_settings import OUTPUT
from yellowdog_cli.utils.output_style import (
    MAX_LINES_COLOURED_TABLE,
    MAX_TABLE_DESCRIPTION,
    REGION_NAMES_WIDTH,
    task_group_status_text,
)
from yellowdog_cli.utils.printing import CONSOLE_TABLE, counted, indent, print_info
from yellowdog_cli.utils.settings import CLOUD_INFO_NO_SUB_REGION, MIB_PER_GIB

if TYPE_CHECKING:
    from yellowdog_client import PlatformClient
    from yellowdog_client.model import (
        Allowance,
        Application,
        CloudProvider,
        ComputeRequirementSummary,
        ComputeRequirementTemplateSummary,
        ComputeRequirementTemplateTestResult,
        ComputeSourceTemplateSummary,
        Group,
        Instance,
        InstanceType,
        InstanceTypePrice,
        KeyringSummary,
        MachineImageFamilySummary,
        Namespace,
        NamespacePolicy,
        Node,
        NodeAction,
        NodeActionQueueSnapshot,
        PermissionDetail,
        Price,
        Region,
        Role,
        SubRegion,
        Task,
        TaskGroup,
        User,
        Worker,
        WorkerPoolSummary,
        WorkRequirementSummary,
    )

    from yellowdog_cli.utils.cloud_info import PricedInstanceType
    from yellowdog_cli.utils.items import Item

_T = TypeVar("_T")


# Maps SDK class names (type(obj).__name__) to their human-readable display names.
# Used by get_type_name() below. Instance and Allowance subtypes are handled
# separately via endswith() special cases in that function, as their class names
# vary (e.g. AWSInstance, AccountAllowance).
TYPE_MAP: dict[str, str] = {
    "AWSAvailabilityZone": "AWS Availability Zones",
    "Application": "Application",
    "ComputeRequirement": "Compute Requirement",
    "ComputeRequirementSummary": "Compute Requirement",
    "ComputeRequirementTemplateSummary": "Compute Requirement Template",
    "ComputeSourceTemplateSummary": "Compute Source Template",
    "ConfiguredWorkerPool": "Configured Worker Pool",
    "Group": "Group",
    "KeyringSummary": "Keyring",
    "MachineImageFamilySummary": "Machine Image Family",
    "Namespace": "Namespace",
    "NamespacePolicy": "Namespace Policy",
    "Node": "Node",
    "PermissionDetail": "Permission",
    "ProvisionedWorkerPool": "Provisioned Worker Pool",
    "Role": "Role",
    "Task": "Task",
    "TaskGroup": "Task Group",
    "User": "User",
    "WorkRequirementSummary": "Work Requirement",
    "Worker": "Worker",
    "WorkerPoolSummary": "Worker Pool",
}


def print_table_core(table: str):
    """
    Core function for printing a table.
    """
    if OUTPUT.no_format or table.count("\n") > MAX_LINES_COLOURED_TABLE:
        print(table, flush=True)
    else:
        CONSOLE_TABLE.print(escape(table), soft_wrap=True)


def get_type_name(obj: Item) -> str:
    """
    Get the display name of an object's type.
    """
    if type(obj).__name__.endswith("Instance"):
        # Special case
        return "Instance"

    if type(obj).__name__.endswith("Allowance"):
        # Special case
        return "Allowance"

    return TYPE_MAP.get(type(obj).__name__, "")


def compute_requirement_table(
    cr_list: list[ComputeRequirementSummary],
) -> tuple[list[str], list[list]]:
    headers = [
        "#",
        "Compute Requirement Name",
        "Namespace",
        "Tag",
        "Status (Tgt/Exp/Alive)",
        "Compute Requirement ID",
    ]
    table = []
    for index, cr in enumerate(cr_list):
        table.append(
            [
                index + 1,
                cr.name,
                cr.namespace,
                cr.tag,
                _status_with_counts(
                    cr.status,
                    cr.targetInstanceCount,
                    cr.expectedInstanceCount,
                    cr.aliveInstanceCount,
                ),
                cr.id,
            ]
        )
    return headers, table


def work_requirement_table(
    wr_summary_list: list[WorkRequirementSummary],
) -> tuple[list[str], list[list]]:
    headers = [
        "#",
        "Work Requirement Name",
        "Namespace",
        "Tag",
        "Status",
        "Tasks",
        "Healthy",
        "Work Requirement ID",
    ]
    table = []
    for index, wr_summary in enumerate(wr_summary_list):
        table.append(
            [
                index + 1,
                wr_summary.name,
                wr_summary.namespace,
                wr_summary.tag,
                _cell(wr_summary.status),
                _counts(wr_summary.completedTaskCount, wr_summary.totalTaskCount),
                _yes_or_no(wr_summary.healthy),
                wr_summary.id,
            ]
        )
    return headers, table


def _work_requirement_column(items: Sequence[Any]) -> bool:
    """
    Whether a table names each row's Work Requirement: when the lister has
    added it ('workRequirementName', for rows of several Work Requirements).
    """
    return any(getattr(i, "workRequirementName", None) is not None for i in items)


def task_group_table(
    task_group_list: list[TaskGroup],
) -> tuple[list[str], list[list]]:
    show_wr_name = _work_requirement_column(task_group_list)
    headers = ["#"]
    if show_wr_name:
        headers.append("Work Requirement")
    headers += ["Task Group Name", "Status", "Tasks", "Task Group ID"]
    table = []
    for index, task_group in enumerate(task_group_list):
        status_msg = task_group_status_text(
            task_group.status, task_group.starved, task_group.waitingOnDependency
        )
        row: list = [index + 1]
        if show_wr_name:
            row.append(getattr(task_group, "workRequirementName", None))
        table.append(
            [
                *row,
                task_group.name,
                status_msg,
                _task_counts(task_group.taskSummary),
                task_group.id,
            ]
        )
    return headers, table


def _task_counts(task_summary: Any) -> str | None:
    """
    A Task Group's Tasks as completed/total, as the Work Requirement table
    gives them; blank without a summary.
    """
    if task_summary is None:
        return None
    completed = sum(
        count or 0
        for status, count in (task_summary.statusCounts or {}).items()
        if getattr(status, "value", status) == "COMPLETED"
    )
    return _counts(completed, task_summary.taskCount)


def task_table(
    task_list: list[Task], task_group_names: dict[str, str] | None = None
) -> tuple[list[str], list[list]]:
    """
    The Tasks' table, each with its Task Group's name, from 'task_group_names'
    (by Task Group ID; a Task Group not in it is left blank), and its Work
    Requirement's where the lister has added it.
    """
    names = task_group_names or {}
    show_wr_name = _work_requirement_column(task_list)
    headers = ["#"]
    if show_wr_name:
        headers.append("Work Requirement")
    headers += ["Task Group", "Task Name", "Status", "Task ID"]
    table = []
    for index, task in enumerate(task_list):
        row: list = [index + 1]
        if show_wr_name:
            row.append(getattr(task, "workRequirementName", None))
        table.append(
            [
                *row,
                names.get(task.taskGroupId or "", ""),
                task.name,
                _cell(task.status),
                task.id,
            ]
        )
    return headers, table


def task_group_names(
    client: PlatformClient, items: Sequence[Task | Worker]
) -> dict[str, str]:
    """
    The names of the Task Groups the Tasks belong to, or the Workers are
    claimed by, by Task Group ID: read from their Work Requirements, which are
    cached, so a listing that has just read them makes no further request. A
    Task Group that is no longer there is left out.
    """
    from yellowdog_cli.utils.entity_utils import get_task_group_by_id
    from yellowdog_cli.utils.exit_codes import NotFoundError

    names: dict[str, str] = {}
    ids = {getattr(item, "taskGroupId", None) for item in items}
    for task_group_id in sorted(i for i in ids if i):
        try:
            task_group = get_task_group_by_id(client, task_group_id)
        except NotFoundError:
            continue
        names[task_group_id] = task_group.name or ""
    return names


def worker_pool_table(
    worker_pool_summaries: list[WorkerPoolSummary],
) -> tuple[list[str], list[list]]:
    headers = [
        "#",
        "Worker Pool Name",
        "Namespace",
        "Type",
        "Priority",
        "Status",
        "Nodes",
        "Workers (Claimed/All)",
        "Healthy",
        "Worker Pool ID",
    ]
    table = []
    for index, worker_pool_summary in enumerate(worker_pool_summaries):
        table.append(
            [
                index + 1,
                worker_pool_summary.name,
                worker_pool_summary.namespace,
                (worker_pool_summary.type or "")
                .split(".")[-1]
                .replace("WorkerPool", ""),
                _number_text(
                    getattr(worker_pool_summary, "provisioningPriority", None)
                ),
                _cell(worker_pool_summary.status),
                worker_pool_summary.registeredNodeCount,
                _counts(
                    worker_pool_summary.claimedWorkerCount,
                    worker_pool_summary.registeredWorkerCount,
                ),
                _yes_or_no(worker_pool_summary.healthy),
                worker_pool_summary.id,
            ]
        )
    return headers, table


def compute_requirement_template_table(
    crt_summaries: list[ComputeRequirementTemplateSummary],
) -> tuple[list[str], list[list]]:
    headers = [
        "#",
        "Name",
        "Namespace",
        "Type",
        "Description",
        "Strategy Type",
        "Compute Requirement Template ID",
    ]
    table = []
    for index, crt_summary in enumerate(crt_summaries):
        type_str = (
            (crt_summary.type or "").split(".")[-1].replace("ComputeRequirement", "")
        )
        strategy_type = (
            (crt_summary.strategyType or "")
            .split(".")[-1]
            .replace("ProvisionStrategy", "")
        )
        table.append(
            [
                index + 1,
                crt_summary.name,
                crt_summary.namespace,
                type_str,
                _truncate_text(crt_summary.description),
                strategy_type,
                crt_summary.id,
            ]
        )
    return headers, table


def compute_source_template_table(
    cst_summaries: list[ComputeSourceTemplateSummary],
) -> tuple[list[str], list[list]]:
    headers = [
        "#",
        "Name",
        "Namespace",
        "Description",
        "Provider",
        "Type",
        "Compute Source Template ID",
    ]
    table = []
    for index, cst_summary in enumerate(cst_summaries):
        type_str = (cst_summary.sourceType or "").split(".")[-1]
        provider = cst_summary.provider
        table.append(
            [
                index + 1,
                cst_summary.name,
                cst_summary.namespace,
                _truncate_text(cst_summary.description),
                provider,
                type_str,
                cst_summary.id,
            ]
        )
    return headers, table


def keyring_table(
    keyring_summaries: list[KeyringSummary],
) -> tuple[list[str], list[list]]:
    headers = [
        "#",
        "Name",
        "Description",
        "Keyring ID",
    ]
    table = []
    for index, keyring in enumerate(keyring_summaries):
        table.append(
            [
                index + 1,
                keyring.name,
                _truncate_text(keyring.description),
                keyring.id,
            ]
        )
    return headers, table


def image_family_table(
    image_family_summaries: list[MachineImageFamilySummary],
) -> tuple[list[str], list[str]]:
    headers = [
        "#",
        "Name",
        "Access",
        "Namespace",
        "OS Type",
        "Image Family ID",
    ]
    table = []
    for index, image_family in enumerate(image_family_summaries):
        table.append(
            [
                index + 1,
                image_family.name,
                image_family.access,
                image_family.namespace,
                image_family.osType,
                image_family.id,
            ]
        )
    return headers, table


def _compute_requirement_column(items: Sequence[Any]) -> bool:
    """
    Whether a table names each row's Compute Requirement: when the rows are
    of more than one ('computeRequirementName', which the lister adds, since
    an Instance or a source does not name its Compute Requirement); of one,
    the line above the table has named it.
    """
    return len({getattr(i, "computeRequirementName", None) for i in items}) > 1


def compute_sources_table(sources: list) -> tuple[list[str], list[list]]:
    """
    A Compute Requirement's sources as provisioned, each with its Compute
    Requirement's name when they are of several. A property a provider's
    sources lack (an on-premise one's region) is a blank cell.
    """
    show_cr_name = _compute_requirement_column(sources)
    headers = ["#"]
    if show_cr_name:
        headers.append("Compute Requirement")
    headers += [
        "Source Name",
        "Provider",
        "Region",
        "Instance Type",
        "Status",
        "Instances (Alive/Expected)",
        "Source ID",
    ]
    table = []
    for index, source in enumerate(sources):
        summary = getattr(source, "instanceSummary", None)
        row: list = [index + 1]
        if show_cr_name:
            row.append(getattr(source, "computeRequirementName", None))
        table.append(
            [
                *row,
                getattr(source, "name", None),
                _cell(getattr(source, "provider", None)),
                getattr(source, "region", None),
                getattr(source, "instanceType", None),
                _cell(getattr(source, "status", None)),
                None
                if summary is None
                else f"{summary.aliveCount or 0}/{summary.expectedCount or 0}",
                source.id,
            ]
        )
    return headers, table


def instances_table(
    instances: list[Instance],
) -> tuple[list[str], list[str]]:
    """
    The Instances' table, each with its Compute Requirement's name when they
    are of several.
    """
    show_cr_name = _compute_requirement_column(instances)
    headers = ["#"]
    if show_cr_name:
        headers.append("Compute Requirement")
    headers += [
        "Provider",
        "Instance Type",
        "Spot",
        "Hostname",
        "Status",
        "Private IP",
        "Public IP",
        "Source ID",
        "Instance ID",
    ]
    table = []
    for index, instance in enumerate(instances):
        row: list = [index + 1]
        if show_cr_name:
            row.append(getattr(instance, "computeRequirementName", None))
        table.append(
            [
                *row,
                instance.provider,
                instance.instanceType,
                _yes_or_no(instance.spot),
                instance.hostname,
                instance.status,
                instance.privateIpAddress,
                instance.publicIpAddress,
                instance.id.sourceId if instance.id else None,
                instance.id.instanceId if instance.id else None,
            ]
        )
    return headers, table


def nodes_table(
    nodes: list[Node],
) -> tuple[list[str], list[str]]:
    show_pool_name = any(getattr(n, "workerPoolName", None) is not None for n in nodes)
    headers = ["#"]
    if show_pool_name:
        headers.append("Worker Pool Name")
    headers += [
        "Provider",
        "Region",
        "RAM",
        "vCPUs",
        "Task Types",
        "Worker Tag",
        "Workers",
        "Status",
        "Node ID",
    ]
    table = []
    for index, node in enumerate(nodes):
        # A Node without details is still listed, so that the numbers a
        # selection is made by are the rows shown
        details = node.details
        row = [index + 1]
        if show_pool_name:
            row.append(getattr(node, "workerPoolName", None))  # type: ignore[union-attr]
        row += [
            None if details is None else details.provider,
            None if details is None else details.region,
            None if details is None else details.ram,
            None if details is None else details.vcpus,
            None if details is None else ", ".join(details.supportedTaskTypes or []),
            None if details is None else details.workerTag,
            len(node.workers or []),
            node.status,
            node.id,
        ]
        table.append(row)
    return headers, table


def workers_table(
    workers: list[Worker], task_group_names: dict[str, str] | None = None
) -> tuple[list[str], list[str]]:
    """
    The Workers' table, each with its Node (the 'nodeId' the lister adds)
    and the name of the Task Group claiming it, from 'task_group_names' (by
    Task Group ID; blank for a Worker unclaimed or a Task Group not in it).
    """
    names = task_group_names or {}
    headers = [
        "#",
        "Worker Pool Name",
        "Task Types",
        "Worker Tag",
        "Status",
        "Claims",
        "Exclusive",
        "Claimed By",
        "Node ID",
        "Worker ID",
    ]
    table = []
    for index, worker in enumerate(workers):
        table.append(
            [
                index + 1,
                getattr(worker, "workerPoolName", None),
                ", ".join(getattr(worker, "taskTypes", None) or []),
                getattr(worker, "workerTag", None),
                worker.status,
                getattr(worker, "claimCount", None),
                _yes_or_no(getattr(worker, "exclusive", None)),
                names.get(worker.taskGroupId or "", ""),
                getattr(worker, "nodeId", None),
                worker.id,
            ]
        )
    return headers, table


def allowances_table(
    allowances: list[Allowance],
) -> tuple[list[str], list[str]]:
    headers = [
        "#",
        "Type",
        "Description",
        "Allowed Hrs",
        "Remaining Hrs",
        "Limit",
        "Reset",
        "Allowances ID",
    ]
    table = []
    for index, allowance in enumerate(allowances):
        table.append(
            [
                index + 1,
                _last_part(allowance.type),
                _truncate_text(allowance.description),
                allowance.allowedHours,
                allowance.remainingHours,
                allowance.limitEnforcement,
                _joined_cells(allowance.resetInterval, allowance.resetType),
                allowance.id,
            ]
        )
    return headers, table


def attribute_definitions_table(
    attribute_definitions: list[dict],
) -> tuple[list[str], list[str]]:
    headers = [
        "#",
        "Name",
        "Type",
        "Title",
        "Description",
    ]
    table = []
    for index, attribute_definition in enumerate(attribute_definitions):
        table.append(
            [
                index + 1,
                attribute_definition.get("name"),
                _last_part(attribute_definition.get("type")),
                attribute_definition.get("title"),
                _truncate_text(attribute_definition.get("description", "")),
            ]
        )
    return headers, table


def aws_availability_zone_table(
    aws_azs: list[AWSAvailabilityZone],
) -> tuple[list[str], list[str]]:
    headers = [
        "#",
        "Availability Zone",
        "Default Subnet ID",
        "Default Security Group ID",
    ]
    table = []
    for index, az in enumerate(aws_azs):
        table.append(
            [
                index + 1,
                az.az,
                az.default_subnet_id,
                az.default_sec_grp.id if az.default_sec_grp else None,
            ]
        )
    return headers, table


def namespaces_table(
    ns_policies: list[Namespace],
) -> tuple[list[str], list[list]]:
    headers = [
        "#",
        "Namespace Name",
        "ID",
        "Deletable",
    ]
    table = []
    for index, namespace in enumerate(ns_policies):
        table.append(
            [
                index + 1,
                namespace.namespace,
                namespace.id,
                _yes_or_no(namespace.deletable),
            ]
        )
    return headers, table


def namespace_policies_table(
    ns_policies: list[NamespacePolicy],
) -> tuple[list[str], list[list]]:
    headers = [
        "#",
        "Namespace",
        "AutoscalingMaxNodes",
    ]
    table = []
    for index, ns_policy in enumerate(ns_policies):
        table.append(
            [
                index + 1,
                ns_policy.namespace,
                ns_policy.autoscalingMaxNodes,
            ]
        )
    return headers, table


def users_table(
    users: list[User],
) -> tuple[list[str], list[list]]:
    from yellowdog_client.model import ExternalUser, InternalUser

    headers = [
        "#",
        "Name",
        "User Type",
        "Username",
        "Email",
        "ID",
    ]
    table = []
    for index, user in enumerate(users):
        if isinstance(user, InternalUser):
            table.append(
                [
                    index + 1,
                    user.name,
                    "Internal",
                    user.username,
                    user.email,
                    user.id,
                ]
            )
        elif isinstance(user, ExternalUser):  # External user
            table.append(
                [
                    index + 1,
                    user.name,
                    "External",
                    "",
                    user.email,
                    user.id,
                ]
            )
    return headers, table


def applications_table(
    applications: list[Application],
) -> tuple[list[str], list[list]]:
    headers = [
        "#",
        "Name",
        "Description",
        "ID",
    ]
    table = []
    for index, application in enumerate(applications):
        table.append(
            [
                index + 1,
                application.name,
                _truncate_text(application.description),
                application.id,
            ]
        )
    return headers, table


def groups_table(
    groups: list[Group],
) -> tuple[list[str], list[list]]:
    headers = [
        "#",
        "Name",
        "Admin Group",
        "Description",
        "Roles",
        "ID",
    ]
    table = []
    for index, group in enumerate(groups):
        table.append(
            [
                index + 1,
                group.name,
                _yes_or_no(group.adminGroup),
                _truncate_text(group.description),
                ", ".join([x.role.name or "" for x in group.roles or []]),
                group.id,
            ]
        )
    return headers, table


def roles_table(
    roles: list[Role],
) -> tuple[list[str], list[list]]:
    headers = [
        "#",
        "Name",
        "Permissions",
        "ID",
    ]
    table = []
    for index, role in enumerate(roles):
        permissions = ", ".join(sorted(x.value for x in role.permissions or []))
        table.append(
            [
                index + 1,
                role.name,
                _truncate_text(permissions),
                role.id,
            ]
        )
    return headers, table


def permissions_table(
    permissions: list[PermissionDetail],
) -> tuple[list[str], list[list]]:
    headers = [
        "#",
        "Name",
        "Scope",
        "Description",
        "Includes",
    ]
    table = []
    for index, permission in enumerate(permissions):
        includes = ", ".join(sorted(permission.includes or []))
        table.append(
            [
                index + 1,
                permission.name,
                permission.scope,
                permission.title,
                includes,
            ]
        )
    return headers, table


def print_table(headers: list[str], rows: list[list], total: bool = False) -> None:
    """
    Print an unnumbered table, framed as the numbered listings are. Cells are
    printed as given: the builders format their numbers, which tabulate would
    otherwise reformat column by column ('0.3450' as '0.345'). With 'total',
    the last row is set apart by the heading's own rule, drawn here rather
    than by tabulate's SEPARATING_LINE, which tabulate 0.9 draws broken; a
    total alone is beneath the heading's rule already. A table with a cell
    of several lines has a rule between every row ('simple_grid', drawn with
    the outline's own characters), or one row's lines would run on into the
    next's.
    """
    multi_line = not total and any(
        isinstance(cell, str) and "\n" in cell for row in rows for cell in row
    )
    text = tabulate(
        rows,
        headers=headers,
        tablefmt="simple_grid" if multi_line else "simple_outline",
        disable_numparse=True,
    )
    if total and len(rows) > 1:
        lines = text.split("\n")
        # Top border, headings, their rule, the rows, the bottom border
        lines.insert(len(lines) - 2, lines[2])
        text = "\n".join(lines)
    print_table_core(indent(text, indent_width=4))


def cloud_regions_table(regions: list[Region]) -> tuple[list[str], list[list]]:
    return ["Provider", "Region"], [
        [_provider_text(region.provider), region.name] for region in regions
    ]


def cloud_sub_regions_table(
    sub_regions: list[SubRegion],
) -> tuple[list[str], list[list]]:
    return ["Provider", "Region", "Sub-region"], [
        [_provider_text(sub_region.provider), sub_region.region, sub_region.name]
        for sub_region in sub_regions
    ]


_INSTANCE_TYPE_HEADERS = ["Provider", "Name", "Arch", "vCPUs", "RAM (GiB)", "GPUs"]


def instance_types_table(
    instance_types: list[InstanceType], region: str | None
) -> tuple[list[str], list[list]]:
    """
    Instance types, with the number of regions each is offered in and their
    names, or, for a listing in one region, its sub-regions there.
    """
    if region is not None:
        headers = [*_INSTANCE_TYPE_HEADERS, "Sub-regions"]
        return headers, [_instance_type_row(t, region) for t in instance_types]
    headers = [*_INSTANCE_TYPE_HEADERS, "Regions", "Region Names"]
    return headers, [
        [*_instance_type_row(t, None), _region_names_text(t)] for t in instance_types
    ]


def priced_instance_types_table(
    priced: list[PricedInstanceType], region: str | None
) -> tuple[list[str], list[list]]:
    """
    Instance types in a region with their on-demand and lowest spot prices,
    those prices per vCPU, and how much less spot costs.
    """
    headers = [
        *_INSTANCE_TYPE_HEADERS,
        "Sub-regions",
        "On-demand",
        "Spot (lowest)",
        "Spot Zone",
        "On-demand/vCPU",
        "Spot/vCPU",
        "Spot saving",
        "Currency",
    ]
    rows = [
        [
            *_instance_type_row(p.instance_type, region),
            _price_text(p.on_demand),
            _price_text(p.spot),
            _sub_region_text(p.spot_sub_region),
            _value_text(p.on_demand_per_vcpu),
            _value_text(p.spot_per_vcpu),
            None if p.spot_saving is None else f"{p.spot_saving:.0f}%",
            _currency_text(p.on_demand or p.spot),
        ]
        for p in priced
    ]
    return headers, rows


def instance_type_prices_table(
    prices: list[InstanceTypePrice],
) -> tuple[list[str], list[list]]:
    headers = [
        "Provider",
        "Region",
        "Sub-region",
        "Instance Type",
        "Usage",
        "OS Licence",
        "Price",
        "Currency",
    ]
    rows = [
        [
            _provider_text(price.provider),
            price.region,
            _sub_region_text(price.subRegion),
            price.instanceType,
            _display_name(price.usageType),
            _os_licence_text(price.operatingSystemLicence),
            _price_text(price.price),
            _currency_text(price.price),
        ]
        for price in prices
    ]
    return headers, rows


def _instance_type_row(instance_type: InstanceType, region: str | None) -> list:
    ram_mib = instance_type.ramInMib
    return [
        _provider_text(instance_type.provider),
        instance_type.name,
        None
        if instance_type.processorArchitecture is None
        else instance_type.processorArchitecture.name,
        _number_text(instance_type.defaultVcpus),
        _number_text(None if ram_mib is None else ram_mib / MIB_PER_GIB),
        _gpus_text(instance_type.defaultGpus),
        _regions_text(instance_type, region),
    ]


def _provider_text(provider: CloudProvider | None) -> str | None:
    return None if provider is None else provider.display_name


def _display_name(value: Any) -> str | None:
    return None if value is None else getattr(value, "display_name", value.name)


def _sub_region_text(sub_region: str | None) -> str | None:
    """
    A price's sub-region; blank for one the service gives for the whole region.
    """
    return None if sub_region in (None, CLOUD_INFO_NO_SUB_REGION) else sub_region


def _os_licence_text(licence: Any) -> str | None:
    """
    The SDK's display name for no licence is 'None', which reads as a value
    the service did not give.
    """
    if licence is not None and licence.name == "NONE":
        return "No licence"
    return _display_name(licence)


def _number_text(value: float | None) -> str | None:
    return None if value is None else f"{value:g}"


def _price_text(price: Price | None) -> str | None:
    return None if price is None or price.value is None else f"{price.value:.4f}"


def _value_text(value: float | None) -> str | None:
    """
    A price worked out from one the service gave, to the prices' 4 places.
    """
    return None if value is None else f"{value:.4f}"


def _currency_text(price: Price | None) -> str | None:
    return None if price is None or price.currency is None else price.currency.name


def _gpus_text(gpus: dict[str, int] | None) -> str | None:
    """
    The GPU count and models, '1 (T4)'; blank for none.
    """
    if not gpus:
        return None
    return f"{sum(gpus.values())} ({', '.join(sorted(gpus))})"


def _region_names_text(instance_type: InstanceType) -> str | None:
    """
    The names of the regions the type is offered in, sorted and wrapped to
    REGION_NAMES_WIDTH.
    """
    from yellowdog_cli.utils.cloud_info import region_names

    names = region_names(instance_type)
    if not names:
        return None
    return textwrap.fill(
        ", ".join(names),
        REGION_NAMES_WIDTH,
        break_long_words=False,
        break_on_hyphens=False,
    )


def _regions_text(instance_type: InstanceType, region: str | None) -> str | None:
    """
    The number of regions the type is offered in, or its sub-regions in the
    region asked for.
    """
    if region is None:
        return str(len(instance_type.regions or []))
    for entry in instance_type.regions or []:
        if entry.name == region:
            return ", ".join(entry.subRegions or []) or None
    return None


def _rewritten_columns(table: list[list]) -> list[int]:
    """
    The columns holding text that tabulate, reading it as a number, would
    print otherwise (a tag of '1.10' as 1.1, '0042' as 42, a name of '1e3'
    as 1000): parsed as numbers no longer, while the rest, the '#' and the
    counts, stay numbers, aligned as such.
    """

    def rewritten(cell: object) -> bool:
        if not isinstance(cell, str):
            return False
        try:
            return str(int(cell)) != cell
        except ValueError:
            pass
        try:
            return format(float(cell), "g") != cell
        except ValueError:
            return False

    return sorted(
        {index for row in table for index, cell in enumerate(row) if rewritten(cell)}
    )


def print_numbered_object_list(
    client: PlatformClient,
    objects: Sequence[Item | str | dict],
    object_type_name: str | None = None,
    override_quiet: bool = False,
    showing_all: bool = False,
    heading: bool = True,
) -> None:
    """
    Print a numbered list of objects, headed by how many there are unless
    the caller has said so ('heading' false).
    Assume that the list supplied is already sorted.
    """
    if not objects:
        return

    if OUTPUT.auto_select_all and OUTPUT.details and OUTPUT.quiet:
        return

    # The line above told what was searched for: this one, how much was found
    type_name = (
        object_type_name if object_type_name is not None else get_type_name(objects[0])  # type: ignore[arg-type]
    )
    if heading:
        print_info(
            f"{'All ' if showing_all else ''}"
            + counted(len(objects), f"{'' if showing_all else 'matching '}{type_name}")
            + ":",
            override_quiet=override_quiet,
        )
    print()

    table_builder = _table_builder(objects[0], object_type_name)
    if table_builder is None:  # No table for the type: its names alone
        table = [
            [index + 1, ":", obj.name]  # type: ignore[union-attr]
            for index, obj in enumerate(objects)
        ]
        print_table_core(
            indent(
                tabulate(
                    table, tablefmt="plain", disable_numparse=_rewritten_columns(table)
                ),
                indent_width=4,
            )
        )
    else:
        if table_builder in (task_table, workers_table):
            headers, table = table_builder(
                objects,  # type: ignore[arg-type]
                task_group_names(client, objects),  # type: ignore[arg-type]
            )
        else:
            headers, table = table_builder(objects)
        print_table_core(
            indent(
                tabulate(
                    table,
                    headers=headers,
                    tablefmt="simple_outline",
                    disable_numparse=_rewritten_columns(table),
                ),
                indent_width=4,
            )
        )
    print(flush=True)


# Builds a numbered table's headers and rows from a list of objects
_TableBuilder = Callable[[Any], tuple[list[str], list]]


def _table_builder(first: object, object_type_name: str | None) -> _TableBuilder | None:
    """
    The table builder for a list whose first object is the one given, or None
    if there is no table for its type.
    """
    if isinstance(first, str):
        return _names_table
    # Attribute definitions are dicts, so are known by the name passed
    if object_type_name == "Attribute Definition":
        return attribute_definitions_table
    for model_class, builder in _model_table_builders():
        if isinstance(first, model_class):
            return builder
    return None


def _names_table(names: Sequence[str]) -> tuple[list[str], list[list]]:
    return ["#", "Name"], [[index + 1, name] for index, name in enumerate(names)]


@cache
def _model_table_builders() -> tuple[tuple[type, _TableBuilder], ...]:
    """
    The table builder for each object type with one, built on first use so
    that importing this module does not import the SDK.
    """
    from yellowdog_client.model import (
        Allowance,
        Application,
        ComputeRequirementSummary,
        ComputeRequirementTemplateSummary,
        ComputeSource,
        ComputeSourceTemplateSummary,
        Group,
        Instance,
        KeyringSummary,
        MachineImageFamilySummary,
        Namespace,
        NamespacePolicy,
        Node,
        PermissionDetail,
        Role,
        Task,
        TaskGroup,
        User,
        Worker,
        WorkerPoolSummary,
        WorkRequirementSummary,
    )

    return (
        (ComputeRequirementSummary, compute_requirement_table),
        (WorkRequirementSummary, work_requirement_table),
        (TaskGroup, task_group_table),
        (Task, task_table),
        (WorkerPoolSummary, worker_pool_table),
        (ComputeRequirementTemplateSummary, compute_requirement_template_table),
        (ComputeSourceTemplateSummary, compute_source_template_table),
        (KeyringSummary, keyring_table),
        (MachineImageFamilySummary, image_family_table),
        (Instance, instances_table),
        (ComputeSource, compute_sources_table),
        (Allowance, allowances_table),
        (AWSAvailabilityZone, aws_availability_zone_table),
        (NamespacePolicy, namespace_policies_table),
        (Node, nodes_table),
        (Worker, workers_table),
        (User, users_table),
        (Application, applications_table),
        (Group, groups_table),
        (Role, roles_table),
        (PermissionDetail, permissions_table),
        (Namespace, namespaces_table),
    )


def sorted_objects(objects: list[_T], reverse: bool = False) -> list[_T]:
    """
    Sort objects by the '--sort' keys, the first the most significant, then
    by their type's own order ('name' for most, 'instanceType' for Instances,
    etc.), which breaks any tie; '--reverse' inverts the whole order.
    """
    if not objects:
        return objects

    if OUTPUT.reverse is not None:
        reverse = OUTPUT.reverse

    names = OUTPUT.sort or ("name",)
    by_type = _type_sort_key(objects[0])
    keys = [
        by_type if name == "name" else _attribute_sort_key(name)
        for name in names
        # A key the objects lack ('createdTime' on an Instance) is passed over
        if name == "name" or _sort_attribute(name, objects[0]) is not None
    ]
    if "name" not in names:
        keys.append(by_type)
    return sorted(objects, key=lambda x: tuple(key(x) for key in keys), reverse=reverse)


# The '--sort' keys read from an attribute of the object, by sort key name:
# the first of its attributes the object has
_SORT_ATTRIBUTES: dict[str, tuple[str, ...]] = {
    "created": ("createdTime",),
    "status": ("status",),
    "namespace": ("namespace",),
    # A Worker Pool's, else a Work Requirement's or Task Group's
    "priority": ("provisioningPriority", "priority"),
}

# The '--sort' keys whose order is highest first
_DESCENDING_SORT_KEYS = frozenset({"priority"})


def _sort_attribute(name: str, sample: object) -> str | None:
    """
    The attribute the sort key 'name' reads on objects like 'sample', or
    None for objects that lack it.
    """
    return next((a for a in _SORT_ATTRIBUTES[name] if hasattr(sample, a)), None)


def _attribute_sort_key(name: str) -> Callable[[Any], tuple[bool, Any]]:
    """
    The sort key named 'name': an object without a value is placed before
    those with one (after them with '--reverse'), never compared with them.
    A status is an enum, so is sorted on its name; a creation time on its
    value; a priority on its value negated, highest first.
    """

    def key(x: Any) -> tuple[bool, Any]:
        attribute = _sort_attribute(name, x)
        value = None if attribute is None else getattr(x, attribute)
        if value is None:
            return (False, "")
        if name in _DESCENDING_SORT_KEYS:
            return (True, -value)
        return (True, value if name == "created" else str(value))

    return key


def _type_sort_key(sample: object) -> Callable[[Any], Any]:
    """
    The order of objects like 'sample' when no '--sort' key separates them.
    """
    from yellowdog_client.model import Allowance, Instance, Node, Task, Worker

    if isinstance(sample, (str, AWSAvailabilityZone)):
        return lambda x: x
    if isinstance(sample, Instance):
        return lambda x: _text(x.instanceType)
    if isinstance(sample, (Node, Worker)):
        # Note: worker_pool_name property is added dynamically in yd_list
        return lambda x: str(x.workerPoolName)
    if isinstance(sample, Allowance):
        return lambda x: _text(x.description)
    if isinstance(sample, Task):  # Sort tasks by their task number
        return lambda x: int(x.id.split(":")[-1])
    if hasattr(sample, "name"):
        return lambda x: _text(x.name)
    return lambda x: _text(getattr(x, "namespace", None))


def _text(value: object) -> str:
    """
    A sort key for a value that may be None, which sorts first.
    """
    return "" if value is None else str(value)


def print_compute_template_test_result(result: ComputeRequirementTemplateTestResult):
    """
    Print the results of a test submission of a Dynamic Compute Template.
    """
    from yellowdog_client.model import ComputeRequirementDynamicTemplateTestResult

    if not isinstance(result, ComputeRequirementDynamicTemplateTestResult):
        print_info("Reports are only available for Dynamic Templates")
        return

    report = result.report
    if report is None:
        return
    sources = report.sources or []
    source_table = [
        [
            "#",
            "Rank",
            "Provider",
            "Type",
            "Region",
            "Instance Type",
            "Source Name",
        ]
    ]
    for index, source in enumerate(sources):
        source_table.append(
            [  # type: ignore[list-item]
                index + 1,
                source.rank,
                source.provider,
                source.type,
                source.region,
                source.instanceType,
                source.name,
            ]
        )
    print(flush=True)
    print_table_core(
        indent(tabulate(source_table, headers="firstrow", tablefmt="simple_outline"))
    )
    print(flush=True)


def _truncate_text(description: str | None):
    """
    Truncate a description to fit within MAX_TABLE_DESCRIPTION.
    """
    if description is None:
        return ""

    return f"{description[: MAX_TABLE_DESCRIPTION - 3] + '...' if len(description) > MAX_TABLE_DESCRIPTION else description}"


def _yes_or_no(true_: bool | None) -> str | None:
    """
    'Yes' or 'No'; blank when the Platform gave neither.
    """
    if true_ is None:
        return None
    return "Yes" if true_ else "No"


def _cell(value: object) -> str | None:
    """
    A value as text, or None, a blank cell, when there is none: str() would
    print 'None'.
    """
    return None if value is None else str(value)


def _last_part(dotted: str | None) -> str | None:
    """
    The last part of a dotted type name ('co.yellowdog...AccountAllowance').
    """
    return None if dotted is None else dotted.split(".")[-1]


def _joined_cells(*values: object) -> str | None:
    """
    The values given, separated by spaces, leaving out those missing; blank
    when all are.
    """
    return " ".join(str(value) for value in values if value is not None) or None


def _counts(*counts: int | None, separated: bool = False) -> str | None:
    """
    Counts as '3/10' ('3,000/10,000' when separated), a missing one blank
    within it ('/10'); blank when all are missing.
    """
    if all(count is None for count in counts):
        return None
    return "/".join(
        "" if count is None else f"{count:,d}" if separated else str(count)
        for count in counts
    )


def _status_with_counts(status: object, *counts: int | None) -> str | None:
    """
    A status followed by its counts, 'RUNNING (2/2/2)', either part left out
    when missing; the counts separated by thousands.
    """
    shown_counts = _counts(*counts, separated=True)
    return _joined_cells(status, None if shown_counts is None else f"({shown_counts})")


def node_action_type_label(action: NodeAction | None) -> str | None:
    """
    Return a short human-readable label for a node action.
    """
    if action is None:
        return None
    path = getattr(action, "path", None)
    match type(action).__name__:
        case "NodeRunCommandAction":
            return f"runCommand({path})"
        case "NodeWriteFileAction":
            return f"writeFile({path})"
        case "NodeCreateWorkersAction":
            return "createWorkers"
        case _:
            return type(action).__name__


NODE_ACTION_QUEUE_HEADINGS = ["Node ID", "Status", "Waiting", "Executing", "Failed"]


def node_action_queue_table(
    rows: list[tuple[str, NodeActionQueueSnapshot]],
) -> list[list]:
    """
    The node action queue table's rows, one per node, under
    NODE_ACTION_QUEUE_HEADINGS.
    """
    table = []
    for node_id, snapshot in rows:
        waiting_count = len(snapshot.waiting) if snapshot.waiting else 0
        executing_label = node_action_type_label(
            snapshot.executing[0] if snapshot.executing else None
        )
        failed_label = node_action_type_label(snapshot.failed)
        table.append(
            [
                node_id,
                snapshot.status.value if snapshot.status else None,
                waiting_count,
                executing_label,
                failed_label,
            ]
        )
    return table


def print_node_action_queue_table(
    rows: list[tuple[str, NodeActionQueueSnapshot]],
):
    """
    Print a consolidated table of NodeActionQueueSnapshot rows, one per node.
    """
    print_table_core(
        indent(
            tabulate(
                node_action_queue_table(rows),
                headers=NODE_ACTION_QUEUE_HEADINGS,
                tablefmt="simple_outline",
            )
        )
    )
    print(flush=True)
