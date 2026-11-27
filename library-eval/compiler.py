#!/usr/bin/env python3
"""Capture compiler-driver argv and apply the baseline policy at build time."""
import json
import os
from pathlib import Path
import re
import shlex
import sys

from support import guard


def main():
    language = Path(sys.argv[0]).name
    config = json.loads(os.environ['LIBRARY_COMPILER_CONFIG'])
    original = sys.argv[1:]
    # CMake and some Makefiles pass response files. Record the expanded arguments
    # while forwarding the original arguments to the compiler.
    args = []
    for token in original:
        if token.startswith('@') and Path(token[1:]).is_file():
            args.extend(shlex.split(Path(token[1:]).read_text()))
        else:
            args.append(token)
    if any(arg.startswith(('-fsanitize', '-DSPECTRE_VARIANT')) for arg in args):
        raise SystemExit('sanitizer and testcase instrumentation flags are prohibited')
    compile_source = any(arg.endswith(('.c', '.cc', '.cpp', '.cxx', '.C', '.S', '.s'))
                         for arg in args if not arg.startswith('-'))
    output = args[args.index('-o') + 1] if '-o' in args else None
    link = bool(output and not set(args).intersection(('-c', '-E', '-S', '-M', '-MM')))
    added = []
    phase = os.environ.get('LIBRARY_PHASE', 'configure')
    if phase in ('build', 'install', 'driver') and (compile_source or link):
        guard(inside=True)
        if compile_source and config['optimize_if_unset'] and not any(
                re.fullmatch(r'-O(?:[0-9]+|g|s|z|fast)?', v) for v in args):
            added.append('-O2')
        if compile_source and config['debug'] and not any(re.match(r'-g(?:$|[0-9]|gdb|dwarf|line)', v) for v in args):
            added.append('-g')
        if link and output and Path(output).name in config['non_pie_drivers']:
            added.append('-no-pie')
    target = config['target_flags']
    prefix = config.get('component_prefix')
    if prefix and link:
        target = [*target, '-L'+prefix+'/lib', '-Wl,-rpath-link,'+prefix+'/lib']
        if phase in ('build', 'install', 'driver'):
            added.append('-Wl,-t')
    argv = [*config[language], *target, *original, *added]
    row = dict(phase=phase, cwd=os.getcwd(), compiler=config[language], target=target,
               project=args, added=added, output=output, compile=compile_source, link=link)
    with Path(config['trace']).open('a') as stream:
        stream.write(json.dumps(row, separators=(',', ':')) + '\n')
    os.execvp(argv[0], argv)


if __name__ == '__main__':
    main()
