#!/usr/bin/env python3
"""Build the selected library matrix and run each successful native cell."""
import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
from itertools import product
import os
from pathlib import Path
import subprocess
import sys

from support import COMPILERS, EXCLUDED_CPUS, ISAS, PACKAGE, read, recipes


def execute(site, library, isa, compiler, structure, attempt, runs):
    args = ['--site', str(site), '--library', library, '--isa', isa, '--compiler',
            compiler, '--structure', structure, '--attempt', attempt]
    build = subprocess.run([sys.executable, '-B', str(PACKAGE/'build.py'), *args]).returncode
    run = None
    if not build and isa == 'x64' and runs:
        run = subprocess.run([sys.executable, '-B', str(PACKAGE/'run.py'), *args]).returncode
    return build, run


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--site', type=Path, required=True)
    parser.add_argument('--library', choices=recipes(), action='append')
    parser.add_argument('--isa', choices=ISAS, action='append')
    parser.add_argument('--compiler', choices=COMPILERS, action='append')
    parser.add_argument('--attempt', default='initial')
    parser.add_argument('--lanes', type=int, default=4)
    parser.add_argument('--build-only', action='store_true')
    args = parser.parse_args()
    os.sched_setaffinity(0, os.sched_getaffinity(0) - EXCLUDED_CPUS)
    cells = [(name, isa, compiler, structure)
             for name in (args.library or recipes())
             for isa, compiler in product(args.isa or ISAS, args.compiler or COMPILERS)
             for structure in read(recipes()[name])['structures']]
    failed = False
    with ThreadPoolExecutor(args.lanes) as pool:
        futures = {pool.submit(execute, args.site, *cell, args.attempt, not args.build_only): cell
                   for cell in cells}
        for future in as_completed(futures):
            cell = '/'.join(futures[future])
            build, run = future.result()
            failed |= bool(build or run)
            print(f'{cell} build={build} run={run if run is not None else "-"}', flush=True)
    return int(failed)


if __name__ == '__main__':
    raise SystemExit(main())
