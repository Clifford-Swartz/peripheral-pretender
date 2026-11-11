# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""Every crate the EDA core links, with its licence, from `cargo metadata`.

    py eda/licences.py            # print the table (Markdown)
    py eda/licences.py --check    # exit 1 if a licence is not on the allowed list,
                                  # or if the table in eda/README.md is out of date

The product is closed source: only permissive licences may be linked
(MIT, Apache-2.0, BSD, Zlib, ISC, Unicode, Unlicense, BSL-1.0, 0BSD, and MPL-2.0 at
most). GPL, LGPL, AGPL and CC-BY-SA code may not. A crate offered under
several licences ("MIT OR Apache-2.0") is taken under a permitted one.
"""
import json
import re
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ALLOWED = {'MIT', 'Apache-2.0', 'BSD-2-Clause', 'BSD-3-Clause', 'Zlib', 'ISC', 'Unicode-3.0', 'Unicode-DFS-2016',
           'Unlicense', 'BSL-1.0', '0BSD', 'MPL-2.0', 'Apache-2.0 WITH LLVM-exception'}
OURS = 'pp-eda'
BEGIN, END = '<!-- licences:begin -->', '<!-- licences:end -->'


def permitted(expression):
    """Whether an SPDX expression can be satisfied with allowed licences only"""
    if not expression:
        return False
    expression = expression.replace('/', ' OR ')
    for alternative in re.split(r'\s+OR\s+', expression.strip('() ')):
        parts = [p.strip('() ') for p in re.split(r'\s+AND\s+', alternative)]
        if all(p in ALLOWED for p in parts):
            return True
    return False


def rows():
    meta = json.loads(subprocess.run(['cargo', 'metadata', '--format-version', '1', '--locked'], cwd=HERE, check=True,
                                     capture_output=True, text=True).stdout)
    by_id = {p['id']: p for p in meta['packages']}
    nodes = {n['id']: n for n in meta['resolve']['nodes']}
    # Which of our crates pull each dependency in, and whether only as a
    # build-time or test-time dependency.
    out = {}
    for member in meta['workspace_members']:
        seen, stack = set(), [(member, 'linked')]
        while stack:
            pid, how = stack.pop()
            for dep in nodes[pid]['deps']:
                kinds = {k['kind'] or 'normal' for k in dep['dep_kinds']}
                child = 'linked' if (how == 'linked' and 'normal' in kinds) else 'build or test only'
                if (dep['pkg'], child) in seen:
                    continue
                seen.add((dep['pkg'], child))
                package = by_id[dep['pkg']]
                if not package['name'].startswith(OURS):
                    row = out.setdefault(package['name'], {'version': package['version'], 'licence': package.get('license') or '',
                                                           'how': child, 'for': set()})
                    if child == 'linked':
                        row['how'] = 'linked'
                    row['for'].add(by_id[member]['name'].replace('pp-eda-', '').replace('pp-eda', 'cli'))
                stack.append((dep['pkg'], child))
    return out


def table(found):
    lines = ['| Crate | Version | Licence | Use | In |', '|---|---|---|---|---|']
    for name in sorted(found):
        r = found[name]
        lines.append(f"| {name} | {r['version']} | {r['licence']} | {r['how']} | {', '.join(sorted(r['for']))} |")
    return '\n'.join(lines)


def main():
    found = rows()
    text = table(found)
    if '--check' not in sys.argv:
        print(text)
        return 0
    bad = {n: r['licence'] for n, r in found.items() if not permitted(r['licence'])}
    readme = (HERE / 'README.md').read_text(encoding='utf8')
    current = readme[readme.index(BEGIN) + len(BEGIN):readme.index(END)].strip() if BEGIN in readme and END in readme else None
    for name, licence in sorted(bad.items()):
        print(f'NOT PERMITTED: {name} is "{licence}"')
    if current != text:
        print('eda/README.md: the dependency table is out of date (py eda/licences.py prints the current one)')
    return 1 if bad or current != text else 0


if __name__ == '__main__':
    sys.exit(main())
