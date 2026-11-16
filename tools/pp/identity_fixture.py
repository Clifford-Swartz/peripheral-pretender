"""Build a shared DSU identity guard from a reviewed exact-device descriptor."""
import hashlib
import json
from pathlib import Path

from .board_modes import load as load_modes


def dsu_identity_plan(board,revision,root):
    root=Path(root)
    review=load_modes(board,revision,root)
    if not review or not review['applicable']:
        raise ValueError('DSU identity fixture needs an exact-revision source review')
    device=review['spec']['device'];path=root/'devices'/(device+'.json')
    descriptor=json.loads(path.read_text(encoding='utf8'));core=descriptor['core']
    signature=core.get('dsu_did_signature');mask=core.get('dsu_did_mask')
    if (type(signature) is not int or type(mask) is not int or not 0<=signature<=0xFFFFFFFF or
            mask!=0xFFFFF0FF):
        raise ValueError('DSU identity fixture requires an exact DID signature/mask with revision in bits11:8')
    did=(signature & mask)|(revision<<8);did_mask=mask|0xF00
    return dict(schema='pp-dsu-identity-plan/1',board=board,device=device,revision=revision,
                did_expected=did,did_mask=did_mask,descriptor_sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
                mode_plan=dict(path=f'tools/pp_web/boards/{board}/mode-plan.json',sha256=hashlib.sha256(review['path'].read_bytes()).hexdigest()),
                expected_line=f'device-fixture: DID=0x{did:08X} mask=0x{did_mask:08X} revision={revision}',
                scope='Exact DSU identity/revision guard only; no peripheral, pin or electrical acceptance is implied.')


def write_dsu_identity_header(plan,destination):
    lines=['/* Generated exact-device DSU identity guard; do not hand-edit. */',
           '#ifndef PP_DEVICE_PLAN_H','#define PP_DEVICE_PLAN_H','#define PP_DEVICE_PLAN_PRESENT 1',
           '#define PP_DEVICE_PLAN_DID '+hex(plan['did_expected'])+'U',
           '#define PP_DEVICE_PLAN_DID_MASK '+hex(plan['did_mask'])+'U',
           '#define PP_DEVICE_PLAN_REVISION '+str(plan['revision'])+'U',
           '#define PP_DEVICE_PLAN_LINE '+json.dumps(plan['expected_line']),'#endif','']
    Path(destination).write_text('\n'.join(lines),encoding='utf8')
