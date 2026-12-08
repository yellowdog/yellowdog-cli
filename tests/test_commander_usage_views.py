"""
The Usage Explorer's Qt-free logic (commander/usage_views.py): the window of a
preset, the arguments of a view, drilling and a row's cells. Needs no Qt.
"""

import os
from dataclasses import replace
from datetime import date, datetime, timedelta, timezone

import pytest

from yellowdog_cli.commander.usage_views import (
    DRILL_PATH,
    INSTANCE_KEYS,
    INSTANCE_LEVEL,
    KEY_VALUE_SEPARATOR,
    PRESETS,
    VIEW_TOP_ROWS,
    Level,
    Scope,
    StartView,
    UnshownFilter,
    command_line,
    day_end_text,
    day_of,
    day_start_text,
    drill,
    drill_rows,
    eligible_keys,
    figure_keys,
    heading,
    moved_key,
    narrowed,
    narrowed_rows,
    preset_window,
    row_cells,
    row_count_text,
    shown_crumbs,
    sort_order,
    toggled_by,
    view_args,
    view_from_args,
    window_time,
)
from yellowdog_cli.utils.command_registry import USAGE_GROUP_KEYS
from yellowdog_cli.utils.paths import user_config_file
from yellowdog_cli.utils.shell_command import shell_command

NOW = datetime(2026, 11, 25, 15, 2, 30, tzinfo=timezone.utc)


def test_first_view_passes_the_window_as_typed():
    assert view_args(
        Scope("7 days ago", "now", None, True), [Level(("namespace",))]
    ) == [
        "--from",
        "7 days ago",
        "--until",
        "now",
        "--by",
        "namespace",
        "--top",
        "500",
        "--cost",
    ]


def test_a_pinned_view_passes_the_reports_window():
    scope = Scope("7 days ago", "now", None, False).pinned_to(
        "2026-11-18T15:02:30Z", "2026-11-25T15:02:30Z"
    )
    assert scope.pinned
    assert view_args(scope, [Level(("namespace",))])[:4] == [
        "--from",
        "2026-11-18 15:02 UTC",
        "--until",
        "2026-11-25 15:02 UTC",
    ]


def test_a_pinned_window_is_written_to_the_minute():
    scope = Scope("24 hours ago", "now", None, False).pinned_to(
        "2026-11-18T10:57:30.559218Z", "2026-11-19T10:57:30.601337+00:00"
    )
    assert (scope.from_text, scope.until_text) == (
        "2026-11-18 10:57 UTC",
        "2026-11-19 10:57 UTC",
    )


def test_window_time_converts_to_utc_and_keeps_what_it_cannot_read():
    assert window_time("2026-11-19T11:57:30.5+01:00") == "2026-11-19 10:57 UTC"
    assert window_time("2026-11-19T10:57:30") == "2026-11-19T10:57:30"
    assert window_time("7 days ago") == "7 days ago"
    assert window_time("") == ""


def test_a_cost_change_keeps_the_pin():
    scope = Scope("a", "b", None, False).pinned_to("x", "y")
    assert replace(scope, cost=True).pinned


def test_namespace_filters_sort_and_refresh():
    levels = [
        Level(("namespace",)),
        Level(
            ("cr",), (("namespace", "team-a"),), "team-a", sort=("total",), reverse=True
        ),
    ]
    assert view_args(Scope("a", "b", "team-*", True), levels, refresh=True) == [
        "--from", "a", "--until", "b", "-n", "team-*", "--by", "cr",
        "--where", "namespace==team-a", "--sort", "total", "--reverse",
        "--top", "500", "--cost", "--refresh",
    ]  # fmt: skip


def test_sort_without_reverse():
    args = view_args(Scope("a", "b", None, False), [Level(("cr",), sort=("cost",))])
    assert args[-4:-2] == ["--sort", "cost"]


def test_a_view_shows_the_first_rows_unless_all_are_asked_for():
    scope = Scope("a", "b", None, False)
    assert view_args(scope, [Level(("cr",))])[-2:] == ["--top", str(VIEW_TOP_ROWS)]
    assert "--top" not in view_args(scope, [Level(("cr",), all_rows=True)])


def test_several_sort_keys_are_one_sort():
    level = Level(("cr", "region"), sort=("region", "total"), reverse=True)
    args = view_args(Scope("a", "b", None, False), [level])
    assert args[-5:-2] == ["--sort", "region,total", "--reverse"]


@pytest.mark.parametrize(
    "level, expected",
    [
        (None, [("total", True)]),
        (Level(("cr",)), [("total", True)]),
        (Level(("cr",), sort=("cr", "running")), [("cr", False), ("running", True)]),
        # --reverse turns every key round
        (
            Level(("cr",), sort=("cr", "running"), reverse=True),
            [("cr", True), ("running", False)],
        ),
    ],
)
def test_sort_order_is_each_key_and_whether_the_most_or_z_is_first(level, expected):
    assert sort_order(level) == expected


def test_a_level_by_nothing_asks_for_by_none():
    levels = [Level(("namespace",)), Level((), (("namespace", "team-render"),))]
    args = view_args(Scope("a", "b", None, False), levels)
    assert args[args.index("--by") + 1] == "none"
    assert args[args.index("--where") + 1] == "namespace==team-render"
    # Find has no column to look in
    find = [Level((), match="render")]
    assert "--where" not in view_args(Scope("a", "b", None, False), find)


def test_a_level_by_nothing_drills_into_nothing():
    assert drill([Level(())], {"instances": 3}) is None


def test_drill_filters_exactly_and_moves_down_the_path():
    levels = drill([Level(("namespace",))], {"namespace": "team-render"})
    assert levels is not None
    assert levels[-1] == Level(("cr",), (("namespace", "team-render"),), "team-render")


def test_drill_filter_is_exact_for_awkward_values():
    for value in ["Render", "team[1]", "=odd", "*", "-"]:
        levels = drill([Level(("tag",))], {"tag": value})
        assert levels is not None
        assert f"tag=={value}" in view_args(Scope("a", "b", None, False), levels)


def test_a_creator_row_with_no_creator_drills_by_a_dash():
    levels = drill([Level(("creator",))], {"creator": "-", "creatorId": None})
    assert levels is not None
    assert levels[-1].filters == (("creator-id", "-"),)


def test_an_unknown_creator_row_drills_by_unknown():
    levels = drill([Level(("creator",))], {"creator": "(unknown)", "creatorId": None})
    assert levels is not None
    assert levels[-1].filters == (("creator-id", "(unknown)"),)


def test_a_creator_row_drills_by_its_id():
    levels = drill(
        [Level(("creator",))],
        {"creator": "render-farm (Application)", "creatorId": "ydid:app:1"},
    )
    assert levels is not None
    assert levels[-1].filters == (("creator-id", "ydid:app:1"),)
    assert levels[-1].label == "render-farm (Application)"


def test_drill_skips_a_key_already_filtered_on():
    drilled = drill([Level(("cr",), (("namespace", "n"),), "n")], {"cr": "farm"})
    assert drilled is not None
    assert drilled[-1].by == ("instance-type",)
    levels = [Level(("namespace",)), Level(("cr",), (("instance-type", "t"),), "t")]
    skipped = drill(levels, {"cr": "x"})
    assert skipped is not None
    # The Instance level, ticked with its describing keys less those fixed
    assert skipped[-1].by == tuple(
        key for key in INSTANCE_KEYS if key not in ("instance-type", "cr")
    )


def test_a_key_off_the_path_starts_from_its_beginning():
    # A key off the path starts from the path's beginning
    off = drill([Level(("region",), (("namespace", "n"),), "n")], {"region": "eu"})
    assert off is not None
    assert off[-1].by == ("cr",)


def test_the_instance_level_is_a_leaf_asking_for_its_ticks_alone():
    assert drill([Level(("instance-id",))], {"instance-id": "i-1"}) is None
    args = view_args(Scope("a", "b", None, False), [Level(("instance-id",))])
    assert args[args.index("--by") + 1] == "instance-id"
    assert INSTANCE_KEYS[0] == "instance-id"


def test_a_level_holding_instance_id_is_a_leaf():
    assert drill([Level(("namespace", "instance-id"))], {"namespace": "a"}) is None
    args = view_args(Scope("a", "b", None, False), [Level(("tag", "instance-id"))])
    assert args[args.index("--by") + 1] == "tag,instance-id"


def test_several_keys_group_and_drill_on_all_of_them():
    top = Level(("namespace", "region"))
    args = view_args(Scope("a", "b", None, False), [top])
    assert args[args.index("--by") + 1] == "namespace,region"
    levels = drill([top], {"namespace": "team-render", "region": "eu-west-2"})
    assert levels is not None
    assert levels[-1] == Level(
        ("cr",),
        (("namespace", "team-render"), ("region", "eu-west-2")),
        f"team-render{KEY_VALUE_SEPARATOR}eu-west-2",
    )
    assert view_args(Scope("a", "b", None, False), levels)[-6:-2] == [
        "--where",
        "namespace==team-render",
        "--where",
        "region==eu-west-2",
    ]


def test_drilling_several_keys_moves_on_after_the_furthest_down_the_path():
    levels = drill(
        [Level(("instance-type", "namespace"))],
        {"instance-type": "t3.large", "namespace": "n"},
    )
    assert levels is not None
    assert levels[-1].by == tuple(k for k in INSTANCE_KEYS if k != "instance-type")


def test_the_eligible_keys_are_those_no_filter_fixes():
    levels = [
        Level(("namespace",)),
        Level(("creator",), (("namespace", "n"),), "n"),
        Level(("cr",), (("creator-id", "ydid:app:1"),), "app"),
    ]
    eligible = eligible_keys(levels)
    assert "namespace" not in eligible
    assert "creator" not in eligible and "creator-id" not in eligible
    assert eligible == tuple(
        k for k in USAGE_GROUP_KEYS if k not in ("namespace", "creator", "creator-id")
    )


def test_toggling_keys():
    assert toggled_by(("namespace",), "region") == ("namespace", "region")
    assert toggled_by(("namespace", "region"), "namespace") == ("region",)
    # The last key unticked totals by nothing: the Total row alone
    assert toggled_by(("namespace",), "namespace") == ()
    assert toggled_by((), "region") == ("region",)
    # Instance ID combines with the others, as any key does
    assert toggled_by(("namespace", "region"), INSTANCE_LEVEL) == (
        "namespace",
        "region",
        INSTANCE_LEVEL,
    )
    assert toggled_by((INSTANCE_LEVEL,), "tag") == (INSTANCE_LEVEL, "tag")
    assert toggled_by(("namespace", INSTANCE_LEVEL), INSTANCE_LEVEL) == ("namespace",)


def test_the_path_and_keys_are_valid():
    assert set(DRILL_PATH) <= set(USAGE_GROUP_KEYS)
    assert set(INSTANCE_KEYS) <= set(USAGE_GROUP_KEYS)


def test_presets():
    assert [preset_window(p, NOW) for p in PRESETS] == [
        ("24 hours ago", "now"),
        ("7 days ago", "now"),
        ("30 days ago", "now"),
        # NOW is a Wednesday: the week from Monday, in UTC
        ("2026-11-23 00:00 UTC", "now"),
        ("2026-11-01 00:00 UTC", "now"),
        ("2026-10-01 00:00 UTC", "2026-11-01 00:00 UTC"),
    ]


def test_last_month_in_january_is_december():
    january = datetime(2027, 1, 5, tzinfo=timezone.utc)
    assert preset_window("Last month", january) == (
        "2026-12-01 00:00 UTC",
        "2027-01-01 00:00 UTC",
    )


def test_months_are_utc_whatever_the_clock():
    # 23:30 on 30 November in UTC-5 is already 1 December in UTC
    late = datetime(2026, 11, 30, 23, 30, tzinfo=timezone(timedelta(hours=-5)))
    assert preset_window("This month", late)[0] == "2026-12-01 00:00 UTC"


def test_command_line_quotes():
    assert command_line(["--where", "cr==a b"], windows=False) == (
        "yd usage --where 'cr==a b'"
    )
    # cmd.exe reads no single quotes: double quotes on Windows
    assert command_line(["--from", "2026-10-01 00:00 UTC"], windows=True) == (
        'yd usage --from "2026-10-01 00:00 UTC"'
    )


def test_command_line_leaves_out_the_explorers_output_options():
    assert (
        command_line(["-c", "config.toml", "--nf", "-q", "--json", "--by", "cr"])
        == "yd usage -c config.toml --by cr"
    )


def test_command_line_names_the_users_own_configuration_by_its_path():
    # Found by no directory but its own: a pasted line still finds it
    path = user_config_file()
    assert command_line(
        ["-c", "config.toml", "--by", "cr"],
        windows=False,
        directory=os.path.dirname(path),
    ) == shell_command(["yd", "usage", "-c", path, "--by", "cr"], windows=False)


def test_command_line_names_any_other_configuration_as_given():
    directory = os.path.join(os.sep, "work", "team-render")
    assert command_line(
        ["-c", "config.toml", "--by", "cr"], windows=False, directory=directory
    ) == ("yd usage -c config.toml --by cr")


def test_command_line_leaves_out_the_views_row_limit():
    # Typed in a terminal, the command shows every row
    assert command_line(["--by", "cr", "--top", "500", "--cost"]) == (
        "yd usage --by cr --cost"
    )


def test_row_cells_format_as_the_cli():
    row = {
        "namespace": "team-a",
        "instances": 1234,
        "seconds": {
            "pending": 0,
            "running": 41 * 3600 + 600,
            "stopping": 1,
            "stopped": 30,
            "terminating": 0,
            "unknown": 60,
            "total": 5_400_000,
        },
        "estimatedCost": 216.4,
        "unpricedRunningHours": 0.5,
        "share": {"hours": 0.4123, "cost": 0.25},
    }
    assert row_cells(row, ["namespace"], True) == [
        "team-a", "1,234", "41:10", "<0:01", "0:00", "<0:01", "0:00", "0:01",
        "1,500:00", "216.40+", "25.0%",
    ]  # fmt: skip
    row["unpricedRunningHours"] = 0
    row["estimatedCost"] = None
    assert row_cells(row, ["namespace"], True)[9] == "-"
    # Without the cost, the share of the time
    assert len(row_cells(row, ["namespace"], False)) == 10
    assert row_cells(row, ["namespace"], False)[9] == "41.2%"
    # No share to give: none of anything
    row["share"] = {"hours": None, "cost": None}
    assert row_cells(row, ["namespace"], True)[10] == "-"
    del row["share"]
    assert row_cells(row, ["namespace"], False)[9] == "-"


def test_heading_reads_as_the_command():
    assert heading("cr") == "Compute Requirement"
    assert heading("instance-type") == "Instance type"


def test_narrowing_to_a_value_drops_its_key_and_filters_by_it():
    level = Level(("namespace", "region"), sort=("region", "total"), reverse=True)
    row = {"namespace": "team-a", "region": "eu-west-2"}
    levels = narrowed([level], "region", row)
    assert levels == [
        level,
        Level(
            ("namespace",),
            (("region", "eu-west-2"),),
            "eu-west-2",
            sort=("total",),
            reverse=True,
        ),
    ]


def test_narrowing_to_a_creator_filters_by_its_id():
    level = Level(("creator", "region"))
    row = {"creator": "alice (User)", "creatorId": "ydid:user:1", "region": "r"}
    [_, narrow] = narrowed([level], "creator", row)
    assert narrow.filters == (("creator-id", "ydid:user:1"),)
    assert narrow.label == "alice (User)"


def test_find_matches_the_first_key_anywhere_in_its_value():
    args = view_args(
        Scope("a", "b", None, False), [Level(("cr", "region"), match="rend")]
    )
    where = [args[i + 1] for i, arg in enumerate(args) if arg == "--where"]
    assert where == ["cr=*rend*"]


def test_a_bracket_found_matches_itself():
    args = view_args(Scope("a", "b", None, False), [Level(("cr",), match="a[1]")])
    assert args[args.index("--where") + 1] == "cr=*a[[]1]*"


def test_a_day_starts_and_ends_at_midnight_utc():
    assert day_start_text(date(2026, 10, 1)) == "2026-10-01 00:00 UTC"
    # The end of a day is the next one's start; of a year's last, the next year
    assert day_end_text(date(2026, 10, 31)) == "2026-11-01 00:00 UTC"
    assert day_end_text(date(2026, 12, 31)) == "2027-01-01 00:00 UTC"


@pytest.mark.parametrize(
    "text, until, day",
    [
        ("2026-10-05 00:00 UTC", False, date(2026, 10, 5)),
        ("2026-10-05 13:30 UTC", False, date(2026, 10, 5)),
        # Until a midnight is until the end of the day before
        ("2026-11-01 00:00 UTC", True, date(2026, 10, 31)),
        ("2026-11-01 09:30 UTC", True, date(2026, 11, 1)),
        ("2026-10-05", False, date(2026, 10, 5)),
        ("7 days ago", False, None),
        ("now", True, None),
        # Not a day or a time there is
        ("2026-02-30", False, None),
        ("2026-11-01 25:00 UTC", False, None),
    ],
)
def test_the_day_a_field_names(text, until, day):
    assert day_of(text, until) == day


@pytest.mark.parametrize(
    "shown, total, text",
    [
        (1, 1, "1 row"),
        (4, 4, "4 rows"),
        (1234, 1234, "1,234 rows"),
        # Rows left out by --top, summed in the '(n more)' row
        (500, 1234, "500 of 1,234 rows"),
    ],
)
def test_row_count_text(shown, total, text):
    assert row_count_text(shown, total) == text


def test_this_week_starts_on_monday_in_utc():
    monday = datetime(2026, 11, 23, 0, 0, 1, tzinfo=timezone.utc)
    sunday = datetime(2026, 11, 29, 23, 59, tzinfo=timezone.utc)
    assert preset_window("This week", monday)[0] == "2026-11-23 00:00 UTC"
    assert preset_window("This week", sunday)[0] == "2026-11-23 00:00 UTC"
    # 20:00 on Sunday in UTC-5 is already Monday in UTC
    late = datetime(2026, 11, 29, 20, 0, tzinfo=timezone(timedelta(hours=-5)))
    assert preset_window("This week", late)[0] == "2026-11-30 00:00 UTC"


def test_several_rows_drill_into_their_values_together():
    rows = [{"namespace": "team-render"}, {"namespace": "team-sim"}]
    levels = drill_rows([Level(("namespace",))], rows)
    assert levels is not None
    assert levels[-1] == Level(
        ("cr",),
        (("namespace", "team-render"), ("namespace", "team-sim")),
        "team-render, team-sim",
    )
    assert [
        arg for arg in view_args(Scope("a", "b", None, False), levels) if "==" in arg
    ] == ["namespace==team-render", "namespace==team-sim"]
    # A key of several values may still be totalled by, as it is not decided
    assert "namespace" in eligible_keys(levels)


def test_many_rows_drilled_into_are_named_by_the_first_and_a_count():
    rows = [{"namespace": name} for name in ("a", "b", "c", "d", "e")]
    levels = drill_rows([Level(("namespace",))], rows)
    assert levels is not None
    assert levels[-1].label == "a, b and 3 more"
    assert len(levels[-1].filters) == 5


def test_rows_alike_in_the_value_drill_into_it_once():
    rows = [{"namespace": "a"}, {"namespace": "a"}]
    levels = drill_rows([Level(("namespace",))], rows)
    assert levels is not None
    assert levels[-1].filters == (("namespace", "a"),)
    assert levels[-1].label == "a"


def test_several_rows_of_several_keys_are_not_drilled_into_together():
    # Each key's values matched separately would take in rows not chosen:
    # (aws, eu) and (gcp, us) would bring in (aws, us) too
    rows = [
        {"provider": "aws", "region": "eu"},
        {"provider": "gcp", "region": "us"},
    ]
    assert drill_rows([Level(("provider", "region"))], rows) is None


def test_a_key_of_several_filters_to_the_selected_rows_values():
    rows = [
        {"provider": "aws", "region": "eu"},
        {"provider": "gcp", "region": "us"},
        {"provider": "aws", "region": "us"},
    ]
    levels = narrowed_rows([Level(("provider", "region"))], "provider", rows)
    assert levels[-1] == Level(
        ("region",), (("provider", "aws"), ("provider", "gcp")), "aws, gcp"
    )


def test_a_breadcrumb_that_fits_shows_every_crumb():
    assert shown_crumbs([30, 100, 100, 80], 20, 310) == [0, 1, 2, 3]


def test_a_breadcrumb_too_long_keeps_its_ends_and_the_crumbs_before_the_last():
    # 30 + 20 (the more button) + 80 leaves room for one of the 100s: the
    # one nearest the end
    assert shown_crumbs([30, 100, 100, 80], 20, 250) == [0, 2, 3]


def test_a_breadcrumb_with_no_room_still_shows_its_ends():
    assert shown_crumbs([30, 100, 100, 80], 20, 50) == [0, 3]
    assert shown_crumbs([30, 80], 20, 50) == [0, 1]


def test_a_level_of_many_values_is_described_by_every_one():
    rows = [{"namespace": name} for name in ("a", "b", "c", "d", "e")]
    levels = drill_rows([Level(("namespace",))], rows)
    assert levels is not None
    # The crumb short, the description whole (the PDF's Within line)
    assert levels[-1].label == "a, b and 3 more"
    assert levels[-1].description == "a, b, c, d, e"
    narrower = narrowed_rows(
        [Level(("provider", "region"))],
        "region",
        [{"provider": "aws", "region": r} for r in ("r1", "r2", "r3", "r4")],
    )
    assert narrower[-1].description == "r1, r2, r3, r4"


def test_a_level_of_one_value_is_described_by_its_label():
    levels = drill([Level(("namespace",))], {"namespace": "team-render"})
    assert levels is not None
    assert levels[-1].description == levels[-1].label == "team-render"


def wheres_of(levels) -> list[str]:
    args = view_args(Scope("a", "b", None, False), levels)
    return [args[i + 1] for i, arg in enumerate(args) if arg == "--where"]


def test_a_key_drilled_into_one_value_is_decided():
    levels = drill([Level(("namespace",))], {"namespace": "team-render"})
    assert levels is not None
    assert "namespace" not in eligible_keys(levels)


def test_the_instance_level_keeps_a_key_of_several_values():
    rows = [{"instance-type": t} for t in ("m7g.16xlarge", "m8g.16xlarge")]
    levels = drill_rows([Level(("instance-type",))], rows)
    assert levels is not None
    assert levels[-1].leaf
    assert "instance-type" in levels[-1].by
    one = drill_rows([Level(("instance-type",))], rows[:1])
    assert one is not None and "instance-type" not in one[-1].by


def test_drilling_into_one_of_several_values_shows_that_one_alone():
    rows = [{"namespace": "team-a"}, {"namespace": "team-b"}]
    levels = drill_rows([Level(("namespace",))], rows)
    assert levels is not None
    # Totalled by the namespace again, then one of them drilled into
    regrouped = [*levels[:-1], replace(levels[-1], by=("namespace",))]
    deeper = drill(regrouped, {"namespace": "team-a"})
    assert deeper is not None
    assert wheres_of(deeper) == ["namespace==team-a"]
    assert "namespace" not in eligible_keys(deeper)


def test_find_narrows_a_key_of_several_values_never_widens_it():
    levels = [
        Level(("namespace",)),
        Level(
            ("namespace",),
            tuple(("namespace", n) for n in ("team-a", "team-b", "other")),
            "team-a, team-b and 1 more",
            match="TEAM",
        ),
    ]
    # Matched as yd usage matches '*team*': in any case
    assert wheres_of(levels) == ["namespace==team-a", "namespace==team-b"]


def test_find_matching_none_of_several_values_matches_nothing():
    levels = [
        Level(("namespace",)),
        Level(
            ("namespace",),
            (("namespace", "team-a"), ("namespace", "team-b")),
            "team-a, team-b",
            match="zzz",
        ),
    ]
    # No Instance's value is empty ('-' stands for none)
    assert wheres_of(levels) == ["namespace=="]


def test_find_on_a_key_with_no_filter_is_a_pattern():
    levels = [Level(("namespace",), match="team")]
    assert wheres_of(levels) == ["namespace=*team*"]


def test_a_scope_counting_some_statuses_asks_for_them():
    scope = Scope("a", "b", None, False, statuses=("running", "stopped"))
    args = view_args(scope, [Level(("namespace",))])
    assert args[args.index("--status") + 1] == "running,stopped"
    assert "--status" not in view_args(
        Scope("a", "b", None, False), [Level(("namespace",))]
    )
    pinned = scope.pinned_to("2026-11-01T00:00:00Z", "2026-11-08T00:00:00Z")
    assert pinned.statuses == ("running", "stopped")


def test_a_rows_cells_are_the_statuses_counted():
    row = {
        "namespace": "a",
        "instances": 2,
        "seconds": {"running": 3600, "total": 3600},
        "share": {"hours": 1.0},
    }
    assert row_cells(row, ["namespace"], False, ("running", "stopped")) == [
        "a",
        "2",
        "1:00",
        "0:00",
        "1:00",
        "100.0%",
    ]
    # A status counted alone is the total: no cell of its own
    assert row_cells(row, ["namespace"], False, ("running",)) == [
        "a",
        "2",
        "1:00",
        "100.0%",
    ]
    every = row_cells(row, ["namespace"], False)
    assert len(every) == 1 + 1 + 3 + 1 + 4


def test_a_scope_is_costed_only_where_running_is_counted():
    assert Scope("a", "b", None, True).costed
    assert Scope("a", "b", None, True, statuses=("running", "stopped")).costed
    pending = Scope("a", "b", None, True, statuses=("pending",))
    assert not pending.costed
    assert "--cost" not in view_args(pending, [Level(("namespace",))])
    assert not Scope("a", "b", None, False).costed


def test_the_total_comes_after_every_status():
    assert figure_keys(True) == [
        "instances",
        "running",
        "stopped",
        "pending",
        "stopping",
        "terminating",
        "unknown",
        "total",
        "cost",
        "share",
    ]
    assert figure_keys(False, ("pending", "running")) == [
        "instances",
        "running",
        "pending",
        "total",
        "share",
    ]
    # A status counted alone is the total
    assert figure_keys(False, ("pending",)) == ["instances", "total", "share"]


def test_a_rows_cells_follow_the_figure_keys():
    row = {
        "namespace": "a",
        "instances": 1,
        "seconds": {"running": 60, "pending": 120, "total": 180},
        "share": {"hours": 1.0},
    }
    cells = row_cells(row, ["namespace"], False)
    keys = figure_keys(False)
    assert cells[1 + keys.index("pending")] == "0:02"
    assert cells[1 + keys.index("total")] == "0:03"


def test_a_grouping_key_moves_within_the_keys():
    assert moved_key(("namespace", "region", "cr"), "region", -1) == (
        "region",
        "namespace",
        "cr",
    )
    assert moved_key(("namespace", "region"), "region", 1) is None


def _from_args(*argv: str) -> StartView:
    """
    The view `yd usage <argv> --explorer` opens, parsed as yd usage parses it.
    """
    from yellowdog_cli.utils.args import CLIParser

    args = CLIParser("yd-usage", list(argv)).args
    return view_from_args(
        args.usage_from,
        args.usage_until,
        args.namespace,
        args.usage_by,
        args.usage_where,
        args.usage_sort,
        bool(args.reverse),
        bool(args.usage_cost),
        args.usage_status,
        args.usage_columns,
        bool(args.usage_refresh),
    )


def _drilled_twice() -> list[Level]:
    first = drill([Level(("namespace",))], {"namespace": "team-a"})
    assert first is not None
    second = drill(first, {"cr": "render"})
    assert second is not None
    return second


@pytest.mark.parametrize(
    "scope, levels",
    [
        (Scope("a", "b", None, False), [Level(("namespace",))]),
        (Scope("a", "b", "team-a", False), _drilled_twice()),
        (
            Scope("a", "b", None, False),
            narrowed_rows(
                [Level(("provider", "region"))],
                "provider",
                [{"provider": "aws"}, {"provider": "gcp"}],
            ),
        ),
        (
            Scope("a", "b", None, False),
            [Level(("cr",), match="a*b[1]", sort=("total",), reverse=True)],
        ),
        (
            Scope("a", "b", None, True, statuses=("running", "stopped")),
            [Level(("region",), sort=("cost", "region"))],
        ),
        (Scope("a", "b", None, False), [Level(())]),
    ],
)
def test_from_args_round_trips_the_views_the_explorer_writes(scope, levels):
    args = view_args(scope, levels, refresh=True)
    view = _from_args(*args)
    assert view.refresh
    assert view_args(view.scope, list(view.levels), view.refresh) == args


def test_drilled_filters_become_a_crumb_per_key():
    view = _from_args(
        "--by", "instance-type", "--where", "namespace==team-a", "--where", "cr==render"
    )
    assert [level.label for level in view.levels] == ["All", "team-a", "render"]
    assert [level.by for level in view.levels] == [
        ("namespace",),
        ("cr",),
        ("instance-type",),
    ]
    assert view.levels[1].filters == (("namespace", "team-a"),)
    assert view.levels[2].filters == (("cr", "render"),)


def test_two_values_of_a_key_are_one_level():
    view = _from_args(
        "--by", "region", "--where", "provider==aws", "--where", "provider==gcp"
    )
    assert [level.label for level in view.levels] == ["All", "aws, gcp"]
    assert view.levels[-1].filters == (("provider", "aws"), ("provider", "gcp"))


def test_no_filter_is_one_level():
    view = _from_args("--by", "cr")
    assert view.levels == (Level(("cr",)),)
    assert not view.refresh


def test_columns_hide_the_rest():
    assert _from_args("--columns", "total").hidden == frozenset(
        set(figure_keys(cost=False)) - {"total"}
    )


@pytest.mark.parametrize(
    "argv, shown",
    [
        ((), {"instances", "running", "stopped", "total", "share"}),
        (
            ("--status", "running,pending"),
            {"instances", "running", "pending", "total", "share"},
        ),
        (("--by", "instance-id"), {"running", "stopped", "total", "share"}),
    ],
)
def test_without_columns_the_default_columns_are_shown(argv, shown):
    # As yd usage's table shows them, and as the explorer's command line
    # leaves --columns out for them
    hidden = _from_args(*argv).hidden
    assert set(figure_keys(cost=False)) - hidden == shown


def test_find_on_a_key_also_given_exactly_is_refused():
    # yd usage matches either; the explorer narrows the values to the text
    with pytest.raises(UnshownFilter, match="key==value"):
        _from_args("--by", "cr", "--where", "cr==render", "--where", "cr=*night*")


@pytest.mark.parametrize(
    "argv",
    [
        ("--where", "provider=aws*"),
        ("--by", "namespace", "--where", "cr=*x*"),
        ("--by", "none", "--where", "namespace=*x*"),
        ("--by", "cr", "--where", "cr=**"),
        ("--by", "cr", "--where", "cr=*a*", "--where", "cr=*b*"),
    ],
)
def test_other_where_forms_are_refused(argv):
    with pytest.raises(UnshownFilter, match="key==value"):
        _from_args(*argv)


def test_creator_id_filter_is_kept_by_id():
    view = _from_args("--by", "cr", "--where", "creator-id==app-1")
    assert view.levels[-1].label == "app-1"
    assert view.levels[-1].filters == (("creator-id", "app-1"),)


def test_a_creator_filter_s_parent_totals_by_creator_as_drilling_does():
    view = _from_args("--by", "cr", "--where", "creator-id==app-1")
    assert view.levels[0].by == ("creator",)
