#!/usr/bin/env python3
"""Stage debug-stripped ELF inputs for a selected cell."""
import argparse
from pathlib import Path
import re
import subprocess
import tempfile

from support import COMPILERS, ISAS, beneath, guard, read, recipes, sha, tracked, verified, write


def stage(site, cell, manifest):
    dest = cell.parent/'rewriter'
    objcopy = 'objcopy'
    if manifest['isa'] != 'x64':
        objcopy = site['toolchains'][manifest['isa']]['target'] + '-objcopy'
    guard(inside=True)
    result = {}
    with tempfile.TemporaryDirectory(dir=dest.parent) as scratch:
        staging = Path(scratch)/'rewriter'
        for name, artifact in manifest['outputs'].items():
            kind = artifact['kind']
            if kind not in ('driver', 'library', 'symlink'):
                continue
            original = verified(beneath(cell, name), artifact['sha256'])
            target = beneath(staging, name)
            target.parent.mkdir(parents=True, exist_ok=True)
            if kind == 'symlink':
                target.symlink_to(artifact['target'])
                continue
            subprocess.run([objcopy, '--strip-debug', original, target], check=True)
            sections = subprocess.check_output(['readelf', '-WS', target], text=True)
            if re.search(r'\]\s+\.z?debug_', sections):
                raise ValueError(f'DWARF debug section in {target}')
            result[name] = dict(original_sha256=artifact['sha256'], sha256=sha(target))
        write(staging/'manifest.json', dict(library=manifest['library'], isa=manifest['isa'],
                                           compiler=manifest['compiler'], structure=manifest['structure'],
                                           tool=objcopy, option='--strip-debug',
                                           outputs=result))
        staging.rename(dest)
    return dest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--site', required=True, type=Path)
    parser.add_argument('--library', required=True, choices=recipes())
    parser.add_argument('--isa', required=True, choices=ISAS)
    parser.add_argument('--compiler', required=True, choices=COMPILERS)
    parser.add_argument('--structure', required=True, choices=('component', 'static'))
    parser.add_argument('--attempt', required=True)
    parser.add_argument('--inside', action='store_true', help=argparse.SUPPRESS)
    args = parser.parse_args()
    if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]*', args.attempt):
        parser.error('attempt must be one directory name')
    recipe = read(recipes()[args.library])
    if args.structure not in recipe['structures']:
        parser.error('select the structure recorded in the recipe')
    path = args.site.resolve()
    site = read(path)
    parts = (args.library, args.isa, args.compiler, args.structure, args.attempt)
    cell = Path(site['output_root']).joinpath('builds', *parts, 'cell')
    manifest = read(cell/'manifest.json')
    if manifest['status'] != 'pass' or manifest['recipe']['source']['sha256'] != recipe['source']['sha256']:
        parser.error('debug stripping requires a successful build of the selected release')
    if args.inside:
        stage(site, cell, manifest)
        return 0
    return tracked(site, path, 'library_build', '-'.join(('libraries-strip', *parts)),
                   'rewriter_inputs.py', [
                       '--library', args.library, '--isa', args.isa, '--compiler', args.compiler,
                       '--structure', args.structure, '--attempt', args.attempt],
                   cell.parent/'rewriter-execution', readonly=[cell])


if __name__ == '__main__':
    raise SystemExit(main())
