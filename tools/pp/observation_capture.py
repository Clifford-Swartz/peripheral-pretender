"""Shared integrity, numeric framing and canonical checked-field decoders.

These decode observations only; each fixture retains its own scientific oracle.
"""
import base64,hashlib,re


def require(condition,message):
    if not condition:raise ValueError(message)


def capture_lines(serial):
    raw=base64.b64decode(serial['raw_base64'],validate=True);text=raw.decode().replace('\r\n','\n').replace('\r','\n')
    require(len(raw)<=65536 and len(raw)==serial['bytes'] and hashlib.sha256(raw).hexdigest()==serial['raw_sha256'] and
        text==serial['text'] and not serial.get('startup_text') and serial.get('reason') in ['complete','firmware_exit'] and
        serial.get('synchronized') is True and type(serial.get('checks',{}).get('firmware_exit_code')) is int,
        'Observation raw capture/integrity failed')
    return text.splitlines()


def frame_values(lines,prefix,count):
    require(type(count) is int and 0<count<=8192 and len(lines)==(count+15)//16,'Observation frame count changed')
    result=[]
    for index,line in enumerate(lines):
        m=re.fullmatch(re.escape(prefix)+r' base=0x([0-9A-F]{4}) words=([0-9A-F]+)',line);n=min(16,count-index*16)
        require(m and int(m[1],16)==index*16 and len(m[2])==n*8,'Observation frame ordering/length changed')
        result.extend(int(m[2][8*k:8*k+8],16) for k in range(n))
    return result


def checked_fields(line,prefix,spec):
    pattern=re.escape(prefix)
    for name,digits in spec:pattern+=re.escape(' '+name+'=0x')+r'([0-9A-F]{'+str(digits)+r'})(\(expected 0x'+('0'*digits)+r'\))?'
    m=re.fullmatch(pattern,line);require(m,'Observation result/cleanup format changed');result={}
    for i,(name,digits) in enumerate(spec):
        value=int(m[1+2*i],16);require(bool(m[2+2*i])==bool(value),'Observation error annotation changed');result[name]=value
    return result
