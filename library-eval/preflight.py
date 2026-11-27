#!/usr/bin/env python3
"""Check the pinned image and record Ubuntu's package-build flags."""
import argparse
from pathlib import Path
import shutil

from build import provenance, ubuntu_flags
from support import COMPILERS, ISAS, capture, guard, read, tracked, write


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--site', type=Path, required=True)
    parser.add_argument('--attempt', choices=('initial', 'final'), default='initial')
    parser.add_argument('--inside', action='store_true', help=argparse.SUPPRESS)
    args = parser.parse_args()
    site = read(args.site)
    output = Path(site['output_root'])/'preflight'
    if args.attempt != 'initial':
        output /= args.attempt
    if not args.inside:
        return tracked(site, args.site.resolve(), 'library_build', 'libraries-preflight',
                       'preflight.py', ['--attempt', args.attempt], output/'execution')
    resources = guard(inside=True)
    tools = {name: shutil.which(name) for name in
             ('make', 'cmake', 'meson', 'ninja', 'perl', 'autoreconf', 'readelf', 'pkg-config')}
    installed = capture(['dpkg-query', '-W', '-f=${Package}:${Architecture} ${Version}\n'])
    write(output/'environment.json', dict(resources=resources, tools=tools, installed=installed.splitlines(),
          ubuntu=ubuntu_flags(), toolchains={f'{isa}-{cc}': provenance(site,isa,cc)
                                             for isa in ISAS for cc in COMPILERS}))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
