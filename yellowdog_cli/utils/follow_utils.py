"""
Utility function to follow event streams.
"""

import logging
import signal
from collections.abc import Callable, Iterator
from contextlib import contextmanager, nullcontext
from dataclasses import dataclass, field
from json import loads as json_loads
from threading import Event, Lock, Thread
from time import monotonic, sleep, time
from typing import Any, cast

import requests
from rich.progress import (
    BarColumn,
    Progress,
    ProgressColumn,
    TaskID,
    TaskProgressColumn,
    TextColumn,
    TimeElapsedColumn,
)
from rich.text import Text
from yellowdog_client.model import (
    ComputeRequirementStatus,
    ProvisionedWorkerPool,
    TaskGroup,
    TaskStatus,
    WorkRequirement,
)

from yellowdog_cli.utils import direct_http
from yellowdog_cli.utils.command_runner import describe_error
from yellowdog_cli.utils.context import RunContext
from yellowdog_cli.utils.event_printing import (
    event_count,
    event_counts,
    event_field,
    print_event,
)
from yellowdog_cli.utils.exit_codes import (
    SESSION_FAILURES,
    ExitCode,
    ReportedFailure,
    classify,
)
from yellowdog_cli.utils.limits import (
    EVENT_STREAM_CONNECT_TIMEOUT,
    EVENT_STREAM_MAX_OUTAGE,
    EVENT_STREAM_MAX_RETRY_INTERVAL,
    EVENT_STREAM_READ_TIMEOUT,
    EVENT_STREAM_RECONNECT_DELAY,
    EVENT_STREAM_RETRY_INTERVAL,
)
from yellowdog_cli.utils.misc_utils import is_http_not_found
from yellowdog_cli.utils.printing import (
    CONSOLE,
    counted,
    plural,
    print_error,
    print_info,
    print_warning,
)
from yellowdog_cli.utils.ydid_utils import YDIDType, get_ydid_type

_LOG = logging.getLogger(__name__)

# Work Requirement terminal states that indicate failure. Shared by yd-wait
# and yd-submit so both agree on what constitutes an unsuccessful WR.
WR_FAILURE_STATUS_VALUES = frozenset({"FAILED", "CANCELLED"})

# A test of whether an action followed is done, given an event's data: for
# an action that leaves its entity alive, whose stream never closes
Settled = Callable[[dict], bool]
_EVENT_DATA_PREFIX = "data:"

# The exit code of each failure to follow an event stream (an invalid YDID,
# an entity not found, a refused or broken connection), with the ID whose
# stream it was, recorded from the daemon threads that follow the streams.
# Consulted by yd-follow for its exit code, and by yd-wait for why each
# entity it waited for may still be live; other commands that follow after
# their primary action ignore it.
_FOLLOW_FAILURES: list[tuple[str | None, ExitCode]] = []
_FOLLOW_FAILURES_LOCK = Lock()


def _record_follow_failure(
    failure: BaseException | ExitCode, ydid: str | None = None
) -> None:
    code = failure if isinstance(failure, ExitCode) else classify(failure)
    with _FOLLOW_FAILURES_LOCK:
        _FOLLOW_FAILURES.append((ydid, code))


def _exit_code_of(codes: set[ExitCode]) -> ExitCode:
    if not codes:
        return ExitCode.SUCCESS
    return codes.pop() if len(codes) == 1 else ExitCode.FAILURE


def follow_errors_occurred() -> bool:
    """
    True if any error occurred while setting up or following event streams.
    """
    with _FOLLOW_FAILURES_LOCK:
        return bool(_FOLLOW_FAILURES)


def follow_exit_code() -> ExitCode:
    """
    The exit code for the streams followed: SUCCESS if all were; the code of
    their failures if all had the same cause (NOT_FOUND, AUTHENTICATION,
    CONNECTION and so on); FAILURE if their causes differed.
    """
    with _FOLLOW_FAILURES_LOCK:
        codes = {code for _, code in _FOLLOW_FAILURES}
    return _exit_code_of(codes)


def follow_exit_code_of(ydid: str) -> ExitCode:
    """
    follow_exit_code() for the one ID's stream alone, so that an entity
    still live once following ended is charged with its own stream's
    failure, never another's.
    """
    with _FOLLOW_FAILURES_LOCK:
        codes = {code for failed, code in _FOLLOW_FAILURES if failed == ydid}
    return _exit_code_of(codes)


def reset_follow_errors() -> None:
    """
    Forget the failures recorded (used by tests).
    """
    with _FOLLOW_FAILURES_LOCK:
        _FOLLOW_FAILURES.clear()


def work_requirement_exit_code(ctx: RunContext, wr_id: str) -> ExitCode:
    """
    The exit code of yd-submit's --exit-on-failure, once a Work Requirement
    has been followed: FAILURE if it ended in a failure state (FAILED or
    CANCELLED) or its status cannot be fetched; if it has not finished
    because following it failed, that failure's own code, since its outcome
    was never seen; otherwise SUCCESS. An authentication or connection
    failure fetching the status is raised as ReportedFailure, to exit with
    its own code. Prints a warning (or error) describing a failure; success
    is left to the caller.
    """
    try:
        wr = ctx.client.work_client.get_work_requirement_by_id(wr_id)
    except Exception as e:
        print_error(f"Could not fetch final status for '{wr_id}': {e}")
        if classify(e) in SESSION_FAILURES:
            # Exits with the failure's own code, not as a failed Work Requirement
            raise ReportedFailure(e)
        return ExitCode.FAILURE
    status = wr.status.value if wr.status else "UNKNOWN"
    if status in WR_FAILURE_STATUS_VALUES:
        print_warning(
            f"Work Requirement '{wr_id}' ended with status '{status}'",
            override_quiet=True,
        )
        return ExitCode.FAILURE
    finished = wr.status is not None and wr.status.finished
    if not finished and (code := follow_exit_code_of(wr_id)) != ExitCode.SUCCESS:
        print_error(
            f"Work Requirement '{wr_id}' could not be followed to its end, so its"
            f" outcome is not known (its status is '{status}')"
        )
        return code
    return ExitCode.SUCCESS


class _WRNameColumn(ProgressColumn):
    """
    Renders the Work Requirement name (stored in task.fields["wr_name"]) in
    brackets with dim styling, for display after the progress bar.
    """

    def render(self, task) -> Text:
        name = task.fields.get("wr_name", "")
        return Text(f"[{name}]" if name else "", style="dim")


# The Task statuses the progress bar counts as done, in the order it shows
# them: RESUBMITTED Tasks have been reissued in another Task Group, as a
# FailurePolicy asks
_DONE_STATUSES = ("COMPLETED", "FAILED", "ABORTED", "CANCELLED", "RESUBMITTED")
# Those the closing warning gives, as not having succeeded
_FAILED_STATUSES = ("FAILED", "ABORTED", "CANCELLED")


@dataclass
class _TaskCounts:
    """
    A Work Requirement's Task counts, as its progress bar shows them: the
    Tasks, and those in each of _DONE_STATUSES.
    """

    total: int = 0
    done: dict[str, int] = field(default_factory=dict)

    def _add(self, total: Any, count: Callable[[str], Any]) -> None:
        """
        Add a Task Group's counts: its Tasks, and count(<status name>) for
        each status, a count left null being 0.
        """
        self.total += event_count(total)
        for status in _DONE_STATUSES:
            self.done[status] = self.done.get(status, 0) + event_count(count(status))

    def add_task_groups(self, task_groups: list[TaskGroup] | None) -> None:
        """
        Add a fetched Work Requirement's Task Groups' counts.
        """
        for task_group in task_groups or []:
            summary = task_group.taskSummary
            if summary:
                counts = summary.statusCounts or {}
                self._add(summary.taskCount, lambda name: counts.get(TaskStatus[name]))

    @staticmethod
    def of_event(event_data: Any) -> "_TaskCounts":
        """
        The counts in a Work Requirement event's Task Groups, a count the
        event leaves null being 0, as print_event() reads them.
        """
        counts = _TaskCounts()
        for task_group in event_field(event_data, "taskGroups") or []:
            status_counts = event_counts(task_group, "taskSummary", "statusCounts")
            counts._add(
                event_field(task_group, "taskSummary", "taskCount"), status_counts.get
            )
        return counts

    def _phrases(self, statuses: tuple[str, ...]) -> list[str]:
        """
        '<n> <status>' for each of the statuses with Tasks in it.
        """
        return [
            f"{self.done[status]:,} {status.lower()}"
            for status in statuses
            if self.done.get(status)
        ]

    def description(self, wr_status: str) -> str:
        """
        The bar's description: the Work Requirement's status and its Tasks
        done of the total, then how many are in each status done (those with
        any).
        """
        done = sum(self.done.values())
        description = f"{wr_status}  {done:,}/{self.total:,}"
        if phrases := self._phrases(_DONE_STATUSES):
            description += "  " + " · ".join(phrases)
        return description

    def show(self, progress: Progress, bar_task: TaskID, wr_status: str) -> None:
        progress.update(
            bar_task,
            total=self.total if self.total > 0 else None,
            completed=self.done.get("COMPLETED", 0),
            description=self.description(wr_status),
        )

    def failures(self) -> str | None:
        """
        The Tasks that did not succeed, as the closing warning gives them, or
        None if there were none.
        """
        return " · ".join(self._phrases(_FAILED_STATUSES)) or None


@dataclass(frozen=True)
class _FetchedWorkRequirement:
    """
    What the progress bar starts from: the Work Requirement, if it could be
    fetched, how long it has run (or ran) and whether it has finished.
    """

    wr: WorkRequirement | None = None
    age_seconds: float = 0.0
    finished: bool = False


def _fetch_for_progress(ctx: RunContext, ydid: str) -> _FetchedWorkRequirement | None:
    """
    The Work Requirement to follow, or None if it does not exist, having
    reported that.
    """
    try:
        wr = ctx.client.work_client.get_work_requirement_by_id(ydid)
    except Exception as e:
        if is_http_not_found(e):
            # Fail fast with a plain error rather than starting the live
            # progress display around an event stream that will just 404
            print_error(f"Work Requirement '{ydid}' not found")
            _record_follow_failure(ExitCode.NOT_FOUND, ydid)
            return None
        # Other fetch errors may be transient; leave them to the event stream
        return _FetchedWorkRequirement()

    finished = wr.status is not None and wr.status.finished
    age_seconds = 0.0
    if finished and wr.createdTime is not None and wr.statusChangedTime is not None:
        # Show how long the WR actually ran, not how long ago we fetched it
        age_seconds = max(0.0, (wr.statusChangedTime - wr.createdTime).total_seconds())
    elif wr.createdTime is not None:
        age_seconds = max(0.0, time() - wr.createdTime.timestamp())
    return _FetchedWorkRequirement(wr, age_seconds, finished)


def follow_work_requirement_with_progress(ctx: RunContext, ydid: str) -> None:
    """
    Follow a Work Requirement event stream, displaying a live Rich progress bar.

    Safe to call from either the main thread or a daemon thread; signal
    handling is skipped automatically when not in the main thread.
    """
    fetched = _fetch_for_progress(ctx, ydid)
    if fetched is None:
        return

    progress = Progress(
        TextColumn("{task.description}"),
        BarColumn(
            complete_style="green4",
            finished_style="green4",
            pulse_style="deep_sky_blue4",
        ),
        TaskProgressColumn(),
        TimeElapsedColumn(),
        _WRNameColumn(),
        console=CONSOLE,
        transient=False,
    )
    wr_name = (fetched.wr.name or "") if fetched.wr is not None else ""
    bar_task = progress.add_task("Starting\u2026", total=None, wr_name=wr_name)
    if fetched.age_seconds > 0:
        progress.tasks[0].start_time = monotonic() - fetched.age_seconds
    if fetched.finished:
        progress.stop_task(bar_task)

    counts = _TaskCounts()
    # Pre-populate from the fetched WR so the bar shows a meaningful state
    # even if no events arrive (e.g. the WR is already in a terminal state).
    if fetched.wr is not None:
        counts.add_task_groups(fetched.wr.taskGroups)
        wr_status = fetched.wr.status.value if fetched.wr.status else ""
        counts.show(progress, bar_task, wr_status)

    def on_event(event: str, ydid_type: YDIDType) -> None:
        nonlocal counts
        if ydid_type is not YDIDType.WORK_REQUIREMENT:
            return
        if (event_data := _event_data(event)) is None:
            return
        counts = _TaskCounts.of_event(event_data)
        counts.show(progress, bar_task, str(event_field(event_data, "status") or ""))

    print_info(f"Tracking progress for Work Requirement '{ydid}'")
    with _cursor_restored_on_interrupt(), progress:
        follow_events(ctx, ydid, YDIDType.WORK_REQUIREMENT, on_event=on_event)

    if (failures := counts.failures()) is not None:
        # A breakdown ('1 failed · 1 aborted'), not one count
        print_warning(f"Work Requirement finished with unsuccessful Tasks: {failures}")


def _restore_cursor() -> None:
    try:
        CONSOLE.file.write("\033[?25h")
        CONSOLE.file.flush()
    except Exception:
        pass


@contextmanager
def _cursor_restored_on_interrupt() -> Iterator[None]:
    """
    Restore the terminal's cursor, which the progress bar hides, when the
    block ends and on a keyboard interrupt, which is then raised as usual.
    The interrupt is caught only in the main thread, the only one signal
    handlers can be set in.
    """
    original_sigint = signal.getsignal(signal.SIGINT)

    def on_sigint(sig: int, frame) -> None:
        _restore_cursor()
        signal.signal(signal.SIGINT, original_sigint)
        signal.default_int_handler(sig, frame)

    try:
        signal.signal(signal.SIGINT, on_sigint)
        in_main_thread = True
    except ValueError:
        in_main_thread = False  # Signal handlers only work in the main thread

    try:
        yield
    finally:
        if in_main_thread:
            signal.signal(signal.SIGINT, original_sigint)
        _restore_cursor()


_FOLLOWABLE = frozenset(
    [YDIDType.WORK_REQUIREMENT, YDIDType.WORKER_POOL, YDIDType.COMPUTE_REQUIREMENT]
)


# Set once a deadline (yd-wait's '--timeout') stops the following: each
# stream's thread then prints nothing more and does not reconnect, and ends
# with the process, being a daemon
_STOP_FOLLOWING = Event()


def follow_ids(
    ctx: RunContext,
    ydids: list[str],
    auto_cr: bool = False,
    timeout: float | None = None,
    settled: Callable[[str], Settled | None] | None = None,
) -> list[str]:
    """
    Creates an event thread for each YDID passed on the command line. With
    'timeout', stops following once that many seconds have passed, whether
    or not every stream has concluded. With 'settled', each stream's own
    test (None for none) of when the action followed is done, for an action
    that leaves its entity alive (see follow_events()).

    Returns the deduplicated list of valid original IDs (WR/WP/CR only, before
    any auto-CR expansion) — callers that need to inspect final status after
    the streams conclude can use this list directly.
    """
    if not ydids:
        return []

    # In the order given, without duplicates
    unique_ydids = list(dict.fromkeys(ydids))
    num_duplicates = len(ydids) - len(unique_ydids)
    if num_duplicates > 0:
        print_warning(f"Ignoring {counted(num_duplicates, 'duplicate YellowDog ID')}")

    # Capture valid original IDs before auto-CR expansion
    valid_original = [
        ydid for ydid in unique_ydids if get_ydid_type(ydid) in _FOLLOWABLE
    ]

    to_follow = list(unique_ydids)
    if auto_cr:
        # Automatically add Compute Requirement IDs for
        # Provisioned Worker Pools, to follow both
        for ydid in unique_ydids:
            if get_ydid_type(ydid) == YDIDType.WORKER_POOL:
                cr_ydid = _compute_requirement_of_worker_pool(ctx, ydid)
                if cr_ydid is not None and cr_ydid not in to_follow:
                    print_info(
                        f"Adding event stream for Compute Requirement '{cr_ydid}'"
                    )
                    to_follow.append(cr_ydid)

    print_info(
        f"Following the {plural('event stream', len(to_follow))} for"
        f" {counted(len(to_follow), 'YellowDog ID')}"
    )

    # Rich only supports one live display at a time, so the progress bar can
    # only be used when following a single Work Requirement
    use_progress = bool(ctx.args.progress)
    if (
        use_progress
        and sum(
            1 for ydid in to_follow if get_ydid_type(ydid) == YDIDType.WORK_REQUIREMENT
        )
        > 1
    ):
        print_warning(
            "'--progress' supports a single Work Requirement only; "
            "using plain event following instead"
        )
        use_progress = False

    # Before any stream starts, or one could see a stop left by an earlier call
    _STOP_FOLLOWING.clear()
    threads: list[Thread] = []

    for ydid in to_follow:
        ydid_type = get_ydid_type(ydid)
        if ydid_type not in _FOLLOWABLE:
            print_error(
                f"Invalid YellowDog ID '{ydid}' (Must be valid YDID for Work"
                " Requirement, Worker Pool or Compute Requirement)"
            )
            _record_follow_failure(ExitCode.FAILURE, ydid)
            continue

        kwargs: dict = {}
        if use_progress and ydid_type == YDIDType.WORK_REQUIREMENT:
            target, args = follow_work_requirement_with_progress, (ctx, ydid)
        else:
            target, args = follow_events, (ctx, ydid, ydid_type)
            if settled is not None and (stream_settled := settled(ydid)) is not None:
                kwargs = {"settled": stream_settled}
        thread = Thread(target=target, args=args, kwargs=kwargs, daemon=True)
        try:
            thread.start()
        except RuntimeError as e:
            print_error(f"Unable to start event thread for '{ydid}': ({e})")
            _record_follow_failure(e, ydid)
            continue
        threads.append(thread)

    # Ctrl-C restores the terminal's cursor, which the progress bar hides
    # from its daemon thread, where no signal handler can be set
    with _cursor_restored_on_interrupt() if use_progress and threads else nullcontext():
        _wait_for_streams(threads, timeout)

    if len(threads) > 1 and not ctx.args.print_pid:
        print_info("All event streams have concluded")

    return valid_original


def follow_after_failure(
    ctx: RunContext,
    ydids: list[str],
    failure: Exception,
    described: str,
    auto_cr: bool = False,
) -> bool:
    """
    With '--follow', follow what a batched provision created before a later
    batch failed ('described': 'Worker Pool', 'Compute Requirement'), as a
    whole provision's would be, having printed the failure first, since it is
    reported then and not again. True if they were followed (or the following
    was interrupted): the caller then raises the failure as reported
    (ReportedFailure), for its own exit code. A session failure (credentials
    refused, connection lost), which following would meet again, is not
    followed, nor anything under '--dry-run'.
    """
    if not (ctx.args.follow and ydids) or ctx.args.dry_run:
        return False
    if classify(failure) in SESSION_FAILURES:
        return False
    print_error(describe_error(failure))
    print_info(f"Following the {plural(described, len(ydids))} provisioned")
    try:
        follow_ids(ctx, ydids, auto_cr=auto_cr)
    except KeyboardInterrupt:
        # Stopping the following leaves the exit code the failure's
        print_info("Stopped following")
    return True


def _wait_for_streams(threads: list[Thread], timeout: float | None) -> None:
    """
    Wait for the streams' threads to end, or, with 'timeout', for that many
    seconds at most, then stopping them. Polled with a short sleep rather
    than join(), so that Ctrl-C is delivered promptly on Windows too: sleep()
    releases the GIL, and Python checks for pending signals on its return.
    """
    deadline = None if timeout is None else monotonic() + timeout
    while any(t.is_alive() for t in threads):
        if deadline is not None and monotonic() >= deadline:
            _STOP_FOLLOWING.set()
            print_warning(
                f"Stopped following after {counted(cast(float, timeout), 'second')}"
            )
            return
        sleep(0.1)


def compute_requirements_of_worker_pools(
    ctx: RunContext, worker_pool_ids: list[str]
) -> list[str]:
    """
    The Compute Requirements of the Worker Pools, in the order given, each
    once, to follow in the pools' place ('yd follow --compute-requirements').
    A pool that cannot be fetched, or a Configured one, which has none, is a
    failure to follow, reported, recorded and left out.
    """
    compute_requirement_ids: list[str] = []
    for worker_pool_id in dict.fromkeys(worker_pool_ids):
        cr_ydid = _compute_requirement_of_worker_pool(
            ctx, worker_pool_id, required=True
        )
        if cr_ydid is None or cr_ydid in compute_requirement_ids:
            continue
        print_info(
            f"Following Compute Requirement '{cr_ydid}' of Worker Pool"
            f" '{worker_pool_id}'"
        )
        compute_requirement_ids.append(cr_ydid)
    return compute_requirement_ids


def _compute_requirement_of_worker_pool(
    ctx: RunContext, worker_pool_id: str, required: bool = False
) -> str | None:
    """
    The Compute Requirement of a Provisioned Worker Pool, to follow with it;
    None for a Configured one, which has none, which with 'required' is a
    failure to follow, reported and recorded. A pool that cannot be fetched
    is a failure to follow, recorded as one.
    """
    try:
        worker_pool = ctx.client.worker_pool_client.get_worker_pool_by_id(
            worker_pool_id
        )
    except Exception as e:
        print_error(
            f"Unable to find the Compute Requirement of Worker Pool"
            f" '{worker_pool_id}': {e}"
        )
        _record_follow_failure(e, worker_pool_id)
        return None
    if isinstance(worker_pool, ProvisionedWorkerPool):
        return worker_pool.computeRequirementId
    if required:
        print_error(
            f"Worker Pool '{worker_pool_id}' is a Configured Worker Pool, which"
            " has no Compute Requirement to follow"
        )
        _record_follow_failure(ExitCode.FAILURE, worker_pool_id)
    return None


def _entity_finished(ctx: RunContext, ydid: str, ydid_type: YDIDType) -> bool | None:
    """
    Whether the entity whose event stream has closed has finished, as the
    Platform closes a stream when it does. A stream closed for any other
    reason (a proxy dropping an idle connection, say) is reconnected. An
    entity whose status cannot be fetched is taken as finished, with a
    warning, rather than reconnected for ever; but an authentication or
    connection failure is reported and recorded, and None returned, for the
    following to stop without the stream counting as concluded.
    """
    try:
        if ydid_type == YDIDType.WORK_REQUIREMENT:
            status = ctx.client.work_client.get_work_requirement_by_id(ydid).status
            return status is None or status.finished
        if ydid_type == YDIDType.WORKER_POOL:
            status = ctx.client.worker_pool_client.get_worker_pool_by_id(ydid).status
            return status is None or status.finished
        status = ctx.client.compute_client.get_compute_requirement_by_id(ydid).status
        return status is None or status == ComputeRequirementStatus.TERMINATED
    except Exception as e:
        if classify(e) in SESSION_FAILURES:
            print_error(
                f"The event stream for '{ydid}' closed, and its status could not be"
                f" checked: {e}"
            )
            _record_follow_failure(e, ydid)
            return None
        print_warning(
            f"The event stream for '{ydid}' closed, and its status could not be"
            f" checked ({e}): taking it to have finished"
        )
        return True


def _event_data(event: str) -> Any:
    """
    An event line's data, parsed from its JSON, or None for a line that is
    not data or whose data is not JSON.
    """
    if not event.startswith(_EVENT_DATA_PREFIX):
        return None
    try:
        return json_loads(event[len(_EVENT_DATA_PREFIX) :])
    except ValueError:
        return None


def _has_settled(ydid: str, event: str, settled: Settled) -> bool:
    """
    settled() on an event's data. A test that cannot be made (one reading
    the entity afresh, whose lookup fails) is warned of, and following goes
    on, but for an authentication or connection failure, which every later
    test would repeat, and which is raised for the stream to stop on.
    """
    if (data := _event_data(event)) is None:
        return False
    try:
        return settled(data)
    except Exception as e:
        if classify(e) in SESSION_FAILURES:
            raise
        print_warning(f"Unable to tell whether '{ydid}' has settled: {e}")
        return False


def _is_read_timeout(e: Exception) -> bool:
    """
    Whether 'e' is a read timeout: while a streamed response is read,
    requests raises urllib3's ReadTimeoutError as a ConnectionError, never
    as the Timeout it raises before the response arrives, so a quiet stream
    would otherwise be taken for a dropped one, and enough quiet spells in a
    row for an outage given up on.
    """
    from urllib3.exceptions import ReadTimeoutError

    return isinstance(e, requests.exceptions.ConnectionError) and any(
        isinstance(arg, ReadTimeoutError) for arg in e.args
    )


class _Outage:
    """
    The reconnection of a stream that has dropped: a wait that doubles from
    EVENT_STREAM_RETRY_INTERVAL to EVENT_STREAM_MAX_RETRY_INTERVAL, for as
    long as the outage has lasted less than EVENT_STREAM_MAX_OUTAGE.
    """

    def __init__(self, ydid: str):
        self._ydid = ydid
        self._started: float | None = None
        self._attempts = 0

    def end(self) -> None:
        self._started = None
        self._attempts = 0

    def wait(self) -> bool:
        """
        Wait before the next attempt to reconnect, and return True; or
        return False, at once, once the outage has lasted too long.
        """
        if self._started is None:
            self._started = monotonic()
        elif monotonic() - self._started >= EVENT_STREAM_MAX_OUTAGE:
            _LOG.debug(
                "'%s': the stream has been down %gs or more: giving up",
                self._ydid,
                EVENT_STREAM_MAX_OUTAGE,
            )
            return False
        delay = min(
            EVENT_STREAM_RETRY_INTERVAL * 2**self._attempts,
            EVENT_STREAM_MAX_RETRY_INTERVAL,
        )
        _LOG.debug(
            "'%s': reconnecting in %gs (attempt %d)",
            self._ydid,
            delay,
            self._attempts + 1,
        )
        sleep(delay)
        self._attempts += 1
        return True


def follow_events(
    ctx: RunContext,
    ydid: str,
    ydid_type: YDIDType,
    on_event: Callable[[str, YDIDType], None] | None = None,
    settled: Settled | None = None,
):
    """
    Follow events for a single YDID: until its entity finishes, as the
    Platform then closes the stream, or, given 'settled', until the first
    event after which settled(<the event's data>) is true, for an action
    that leaves its entity alive (a hold, a stop, a resize), whose stream
    never closes of itself.

    If on_event is provided it is called for each raw SSE line instead of
    print_event(), allowing callers to handle events themselves (e.g. to
    update a progress bar).

    A stream that drops is reconnected (see _Outage), as is one that closes
    while its entity is still live (_entity_finished()). A first connection
    that fails is reported at once. An outage ends only once a stream
    delivers an event, so a connection that keeps dropping before any is
    given up on too. Each failure is recorded for the exit code
    (follow_exit_code()).
    """
    outage = _Outage(ydid)
    connected = False
    concluded = False
    while not _STOP_FOLLOWING.is_set():
        try:
            response = direct_http.get(
                headers={
                    "Authorization": f"yd-key {ctx.config.key}:{ctx.config.secret}"
                },
                url=get_event_url(ctx, ydid, ydid_type),
                stream=True,
                timeout=(EVENT_STREAM_CONNECT_TIMEOUT, EVENT_STREAM_READ_TIMEOUT),
            )
        except requests.exceptions.RequestException as e:
            if connected and outage.wait():
                continue
            print_error(
                f"Unable to {'reconnect' if connected else 'connect'} to the event"
                f" stream for '{ydid}': {e}"
            )
            _record_follow_failure(e, ydid)
            break

        with response:
            if response.status_code != 200:
                try:
                    error_text = response.json()["message"]
                except Exception:
                    error_text = "(JSON error cannot be decoded)"
                print_error(f"'{ydid}': {error_text}")
                # An HTTPError carrying the response, classified by its status
                _record_follow_failure(
                    requests.HTTPError(error_text, response=response), ydid
                )
                break

            _LOG.debug(
                "'%s': event stream %s", ydid, "reconnected" if connected else "open"
            )
            connected = True
            if response.encoding is None:
                response.encoding = "utf-8"

            try:
                for event in response.iter_lines(decode_unicode=True):
                    if _STOP_FOLLOWING.is_set():
                        return
                    if event and isinstance(event, str):
                        # Only a stream that delivers ends an outage: one that
                        # is accepted and drops before any event, over and over,
                        # is still the one outage, and is given up on
                        outage.end()
                        if on_event is not None:
                            on_event(event, ydid_type)
                        else:
                            print_event(event, ydid_type)
                        if settled is not None and _has_settled(ydid, event, settled):
                            print_info(
                                f"'{ydid}' has done what was asked of it:"
                                " stopped following"
                            )
                            return

            except requests.exceptions.Timeout:
                # A read timeout just means a quiet (or silently dropped)
                # connection; reconnect without alarming the user
                _LOG.debug(
                    "'%s': no event for %gs: reconnecting",
                    ydid,
                    EVENT_STREAM_READ_TIMEOUT,
                )
                continue

            except (
                requests.exceptions.ChunkedEncodingError,
                requests.exceptions.ConnectionError,
                ConnectionResetError,
            ) as e:
                if _is_read_timeout(e):
                    _LOG.debug(
                        "'%s': no event for %gs: reconnecting",
                        ydid,
                        EVENT_STREAM_READ_TIMEOUT,
                    )
                    continue  # Quiet, as above, however long
                print_warning(f"Event stream interruption for '{ydid}' (reconnecting)")
                if outage.wait():
                    continue
                print_error(f"Unable to reconnect to the event stream for '{ydid}'")
                _record_follow_failure(ExitCode.CONNECTION, ydid)
                break

            except Exception as e:
                print_error(f"Event stream error: {e}")
                _record_follow_failure(e, ydid)
                break

        # Closed cleanly: by the Platform once the entity has finished, or by
        # something in between, in which case it is reconnected
        if _STOP_FOLLOWING.is_set():
            return
        finished = _entity_finished(ctx, ydid, ydid_type)
        if finished is None:  # Reported and recorded
            break
        _LOG.debug(
            "'%s': the stream closed, %s",
            ydid,
            "the entity having finished"
            if finished
            else f"the entity still live: reconnecting in {EVENT_STREAM_RECONNECT_DELAY:g}s",
        )
        if finished:
            concluded = True
            break
        sleep(EVENT_STREAM_RECONNECT_DELAY)

    if concluded:
        print_info(f"Event stream concluded for '{ydid}'")


def get_event_url(ctx: RunContext, ydid: str, ydid_type: YDIDType) -> str:
    """
    Get the event stream URL. Assumes we've already checked that the
    YDID is one of these types.
    """
    if ydid_type is YDIDType.WORK_REQUIREMENT:
        return f"{ctx.config.url}/work/requirements/{ydid}/updates"
    if ydid_type == YDIDType.WORKER_POOL:
        return f"{ctx.config.url}/workerPools/{ydid}/updates"
    return f"{ctx.config.url}/compute/requirements/{ydid}/updates"
