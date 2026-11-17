"""Create/check a prepared fixture's immutable qualification freeze; no probe I/O."""
import argparse,json,sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from tools.pp.qualification_freeze import create,verify
from scripts.run_hardware_recovery_test import process_identities

def main():
    ap=argparse.ArgumentParser(description=__doc__);ap.add_argument('workspace',type=Path)
    ap.add_argument('--check',action='store_true');ap.add_argument('--preserve-pid',type=int,action='append',default=[])
    a=ap.parse_args()
    if a.check:result=verify(a.workspace)
    else:
        identities=process_identities(a.preserve_pid)
        if len(identities)!=len(a.preserve_pid):ap.error('Every protected process must exist before freezing')
        result=create(a.workspace,protected_processes=identities)
    print(json.dumps(dict(ok=True,physical_programming=False,**result)))
if __name__=='__main__':main()
