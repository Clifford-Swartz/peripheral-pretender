import subprocess, json, hashlib
from pathlib import Path
root=Path(__file__).resolve().parent
config=json.loads((root/"fixture.json").read_text(encoding="utf8"))
cc=Path(config["compiler"])
dfp=Path(config["pack"])
r=subprocess.run([str(cc),'-mmcu=avr64ea48','-B',str(dfp/'gcc/dev/avr64ea48'),'-isystem',str(dfp/'include'),'-O0','-g3','-std=gnu11','-Wall','-Wextra','-o',str(root/'acceptance.elf'),str(root/'main.c'),str(root/'console.c')],capture_output=True,text=True,cwd=root)
report={'exit_code':r.returncode,'stdout':r.stdout,'stderr':r.stderr,'source_sha256':hashlib.sha256((root/'main.c').read_bytes()).hexdigest()}
if r.returncode==0:report['elf_sha256']=hashlib.sha256((root/'acceptance.elf').read_bytes()).hexdigest()
(root/'build-report.json').write_text(json.dumps(report,indent=2),encoding='utf8')
print(json.dumps(report));raise SystemExit(r.returncode)
