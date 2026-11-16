import json, sys
from pathlib import Path
root=Path(__file__).resolve().parent
config=json.loads((root/"fixture.json").read_text(encoding="utf8"))
sys.path.insert(0,config["repo"])
from harness import vcom
ports=vcom.find_ports(config['serial'])
if len(ports)!=1:raise RuntimeError('Expected exact Nano serial')
port=vcom.open_port(ports[0].device,115200)
try:
    (root/'uart-ready.json').write_text(json.dumps({'ready':True,'port':ports[0].device}),encoding='utf8')
    result=vcom.capture(port,12)
finally:port.close()
report={'source':'physical Nano USB serial','port':ports[0].device,'exit_code':result.exit_code,'uart':result.text,'duration_s':result.duration_s}
(root/'uart-result.json').write_text(json.dumps(report,indent=2),encoding='utf8')
print(json.dumps(report));raise SystemExit(0 if result.exit_code==0 else 1)
