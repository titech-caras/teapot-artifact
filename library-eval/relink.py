"""Replace selected upstream link arguments and change the output name."""
import json
import os
from pathlib import Path
import sys

trace, name, output, *replacements = sys.argv[1:]
commands = [json.loads(line) for line in Path(trace).read_text().splitlines()]
links = [row for row in commands if row['link'] and Path(row['output']).name == name]
if len(links) != 1:
    raise SystemExit(f'expected one link for {name}, found {len(links)}')
link = links[0]
args = link['project']
for old, new in zip(replacements[::2], replacements[1::2], strict=True):
    if args.count(old) != 1:
        raise SystemExit(f'expected one occurrence of {old}')
    args[args.index(old)] = new
args[args.index('-o')+1] = output
os.chdir(link['cwd'])
argv = [os.environ['CC'], *args]
os.execvp(argv[0], argv)
