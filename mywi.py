#!/usr/bin/env python

import sys

import mwi


def main() -> int:
    """Run the CLI and translate the controller result into an exit code.

    The code tells how the work went (A09), not merely that the controller
    reached its end. 0 when the work was done or there was nothing to do; a
    partial failure too, its errors counted in the summary line. 1 for a
    land not found, a land name already taken, a value refused, a cancelled
    confirmation (decision D-13) or a closed stdin (`Aborted (no input)`),
    an export without a record, a run where every unit attempted failed, a
    write lost to a lock, a `--db` file not found or of another program, or
    an unhandled exception. An error on the database file (locked, read-only,
    full, damaged: `model.is_file_error`) is one line on stderr; every other
    exception keeps its traceback. 2 for a usage error: argparse exits with
    it on its own, and the engine's `core.UsageError` (an unknown object or
    verb, a missing sub-verb, a required argument absent) is caught here, its
    message written on stderr without a traceback.

    Fail-safe on purpose: anything that is not an explicit 1 is a failure, so
    a controller that forgets to return cannot pass for a success.

    `--version`, as an exact token anywhere on the line, is answered before
    `mwi.cli` is imported: that import loads `settings.py` and creates the
    data folder, which a version probe must not require. Whatever else is on
    the line is ignored.

    Standard output is line buffered from the start, when the stream allows
    it: into a pipe it is block buffered otherwise, and what a command
    printed before a hard end (a killed job) never reached the reader.
    """
    reconfigure = getattr(sys.stdout, 'reconfigure', None)
    if reconfigure is not None:
        reconfigure(line_buffering=True)

    if '--version' in sys.argv[1:]:
        print('mywebintelligence %s' % mwi.__version__)
        return 0

    from mwi.redaction import print_exception
    sys.excepthook = print_exception

    from mwi import cli
    from mwi.core import UsageError
    from mwi.model import file_error_behind
    try:
        return 0 if cli.command_input() == 1 else 1
    except UsageError as error:
        print(error, file=sys.stderr)
        return 2
    except Exception as error:
        file_error = file_error_behind(error)
        if file_error is None:
            raise
        print('Database error: %s' % file_error, file=sys.stderr)
        return 1


if __name__ == '__main__':
    sys.exit(main())
