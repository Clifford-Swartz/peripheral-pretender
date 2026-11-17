"""Validated data-only probe capabilities, shared by all PCB projects."""
import hashlib
import json
from pathlib import Path
from functools import lru_cache

PATH = Path(__file__).with_name('probe_models.json')


@lru_cache(maxsize=4)
def parse(text):
    data = json.loads(text)
    if not isinstance(data, dict) or type(data.get('schema')) is not int or data['schema'] != 1 or not isinstance(data.get('circuits'), dict):
        raise ValueError('Unsupported PCB probe catalog schema')
    for model, profile in data['circuits'].items():
        if not isinstance(profile, dict):
            raise ValueError(f'Invalid probe profile in {model}')
        roles = profile.get('routed_required_roles', [])
        if not isinstance(roles, list) or not all(isinstance(role, str) and role for role in roles) or len(set(roles)) != len(roles):
            raise ValueError(f'Invalid routed connection roles in {model}')
        for rule in profile.get('signals', []):
            pins, bits = rule.get('pins', []), rule.get('bits', [])
            if rule.get('kind') not in ('model_bit', 'indicator_bit') or not rule.get('property') or not rule.get('part'):
                raise ValueError(f'Invalid probe signal in {model}')
            if not pins or len(pins) != len(bits) or len(set(pins)) != len(pins) or not all(isinstance(p, str) and p for p in pins):
                raise ValueError(f'Invalid probe pin list in {model}')
            if not all(type(bit) is int and 0 <= bit < 32 for bit in bits):
                raise ValueError(f'Invalid probe bit in {model}')
        for rule in profile.get('unavailable', []):
            if not rule.get('part') or not rule.get('pins') or not rule.get('reason'):
                raise ValueError(f'Invalid unavailable probe rule in {model}')
        for rule in profile.get('internal_unavailable', []):
            if not rule.get('parts') or not rule.get('reason'):
                raise ValueError(f'Invalid internal probe rule in {model}')
    for rule in data.get('components', []):
        if not rule.get('kind') or not rule.get('pin_names') or not rule.get('reason'):
            raise ValueError('Invalid component probe rule')
    aliases = data.get('device_aliases', {})
    if not isinstance(aliases, dict):
        raise ValueError('Invalid device aliases')
    for device, profile in aliases.items():
        if (not device or not isinstance(profile, dict) or not profile.get('source') or
                not isinstance(profile.get('ordercodes'), list) or not profile['ordercodes'] or
                not all(isinstance(code, str) and code for code in profile['ordercodes'])):
            raise ValueError('Invalid device aliases')
    return data, hashlib.sha256(text.encode('utf8')).hexdigest()


def load():
    # Content-keyed cache: an updated definition is picked up on the next
    # project snapshot, without a stale process-lifetime registry.
    return parse(PATH.read_text(encoding='utf8'))
