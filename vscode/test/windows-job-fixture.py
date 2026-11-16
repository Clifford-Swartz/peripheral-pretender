"""Bounded benign process tree for the hardware supervisor integration test."""
import json
import os
from pathlib import Path
import subprocess
import sys
import time

mode, folder = sys.argv[1:]
folder = Path(folder)
if mode == 'churn':
    children = []
    for _ in range(32):
        while sum(p.poll() is None for p in children) >= 4:
            time.sleep(.001)
        children.append(subprocess.Popen([sys.executable, '-c', 'import time;time.sleep(.025)'],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            creationflags=subprocess.CREATE_NO_WINDOW))
    for child in children:
        child.wait()
    (folder / 'churn.json').write_text(json.dumps(dict(children=32)), encoding='utf8')
    raise SystemExit(0)
elif mode in ('root', 'exit-root'):
    child = subprocess.Popen([sys.executable, __file__, 'leaf', str(folder)],
                             stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL, creationflags=subprocess.CREATE_NO_WINDOW)
    (folder / 'tree.json').write_text(json.dumps(dict(root=os.getpid(), leaf=child.pid)), encoding='utf8')
    if mode == 'exit-root':
        raise SystemExit(0)
else:
    (folder / 'leaf.pid').write_text(str(os.getpid()), encoding='ascii')
time.sleep(120)
