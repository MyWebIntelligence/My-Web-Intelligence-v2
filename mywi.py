#!/usr/bin/env python

import sys

import mwi


def main() -> int:
    """Run the CLI and translate the controller result into an exit code.

    The code tells how the work went (A09), not merely that the controller
    reached its end. 0 when the work was done or there was nothing to do; a
    partial failure too, its errors counted in the summary line. 1 for a
    land not found, a land name already taken, a value refused, a cancelled
    confirmation (decision D-13), an export without a record, a run where
    every unit attempted failed, a write lost to a lock, a `--db` file not
    found or an unhandled exception. Argparse keeps its own
    2 for a usage error.

    Fail-safe on purpose: anything that is not an explicit 1 is a failure, so
    a controller that forgets to return cannot pass for a success.

    `--version`, as an exact token anywhere on the line, is answered before
    `mwi.cli` is imported: that import loads `settings.py` and creates the
    data folder, which a version probe must not require. Whatever else is on
    the line is ignored.
    """
    if '--version' in sys.argv[1:]:
        print('mywebintelligence %s' % mwi.__version__)
        return 0

    from mwi import cli
    return 0 if cli.command_input() == 1 else 1


if __name__ == '__main__':
    sys.exit(main())
