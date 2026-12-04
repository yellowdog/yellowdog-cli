#!/usr/bin/env python3

"""
A script to follow event streams.
"""

import sys

from yellowdog_cli.utils.context import RunContext
from yellowdog_cli.utils.follow_utils import (
    compute_requirements_of_worker_pools,
    follow_exit_code,
    follow_ids,
)
from yellowdog_cli.utils.named_targets import resolve_targets
from yellowdog_cli.utils.results import results_are_streamed
from yellowdog_cli.utils.wrapper import main_wrapper


@main_wrapper
def main(ctx: RunContext):
    # Under '--json' the events are the output, printed as JSON as they
    # arrive, with no document after them
    results_are_streamed()

    # At least one ID is required, and each must be a Work Requirement's,
    # Worker Pool's or Compute Requirement's, as the command line is parsed
    # A noun verb's names are looked up first, and its name patterns matched
    # among the unfinished
    targets = resolve_targets(
        ctx, ctx.args.yellowdog_ids, ctx.args.named_target_type, live_only=True
    )
    if not targets:
        # Every pattern's matches have finished, as it has said
        return
    if ctx.args.compute_requirements_of_pools:
        # Each Worker Pool's Compute Requirement in its place; a pool that has
        # none has been reported, and is left to the exit code below
        targets = compute_requirements_of_worker_pools(ctx, targets)
    follow_ids(ctx, targets, ctx.args.auto_cr)

    # If any stream could not be followed (entity not found, credentials
    # refused, connection lost for good), exit with the code its failure has,
    # or 1 if the streams failed for different reasons; the errors have
    # already been printed
    if exit_code := follow_exit_code():
        sys.exit(exit_code)


# Entry point
if __name__ == "__main__":
    main()
