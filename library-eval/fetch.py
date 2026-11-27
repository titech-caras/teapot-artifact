#!/usr/bin/env python3
"""Populate the configured release cache with verified source and dependency archives."""
import argparse
from pathlib import Path
import tempfile
import urllib.request
import shutil

from support import beneath, read, recipes, source_root, verified


def fetch(site, pin, artifact):
    root = source_root(site, pin)
    root.mkdir(parents=True, exist_ok=True)
    target = beneath(root, artifact['archive'])
    if target.exists():
        verified(target, artifact['sha256'])
        return
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=target.parent) as staging:
        temporary = Path(staging)/target.name
        with urllib.request.urlopen(artifact['url'], timeout=90) as response, temporary.open('wb') as stream:
            shutil.copyfileobj(response, stream)
        verified(temporary, artifact['sha256'])
        temporary.replace(target)
    print(target)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--site', type=Path, required=True)
    parser.add_argument('--library', choices=recipes(), action='append')
    args = parser.parse_args()
    site = read(args.site)
    for name in args.library or recipes():
        recipe = read(recipes()[name])
        for pin in [recipe['source'], *recipe.get('dependencies', {}).values()]:
            if pin['store'] != 'releases':
                continue
            if 'debs' in pin:
                for artifacts in pin['debs'].values():
                    for artifact in artifacts:
                        fetch(site, pin, artifact)
            else:
                fetch(site, pin, pin)


if __name__ == '__main__':
    main()
