"""Scoped exact-C0 timing scenarios with immutable historical definitions."""
from copy import deepcopy
import hashlib

PROFILE_IDS = ('observed-nominal', 'published-max')
LEGACY_NOMINAL_NS = dict(eraseTimeNs=499000, writeTimeNs=220000,
                  dataEraseTimeNs=478000, dataWriteTimeNs=215000,
                  dataEmptyWriteTimeNs=18750)
LEGACY_MAXIMUM_NS = dict(eraseTimeNs=10500000, writeTimeNs=2500000,
                  dataEraseTimeNs=10500000, dataWriteTimeNs=2500000,
                  dataEmptyWriteTimeNs=2500000)
CURRENT_CONTRACT = 'pp-nvm-timing-v2'
NOMINAL_NS = dict(LEGACY_NOMINAL_NS, mainEmptyWriteTimeNs=23750)
MAXIMUM_NS = dict(LEGACY_MAXIMUM_NS, mainEmptyWriteTimeNs=2500000)


def profile(name, device, revision, *, contract=CURRENT_CONTRACT):
    if type(name) is not str or name not in PROFILE_IDS:
        raise ValueError('NVM timing profile must be observed-nominal or published-max')
    if str(device).lower() != 'pic32cm5164jh01048' or type(revision) is not int or revision != 2:
        raise ValueError('NVM timing profiles require exact PIC32CM5164JH01048 revision 2')
    if contract not in {'pp-nvm-timing-v1', CURRENT_CONTRACT}:
        raise ValueError('Unknown NVM timing profile contract')
    stress = name == 'published-max'
    legacy = contract == 'pp-nvm-timing-v1'
    times = (LEGACY_MAXIMUM_NS if stress else LEGACY_NOMINAL_NS) if legacy else (MAXIMUM_NS if stress else NOMINAL_NS)
    result = dict(contract=contract, id=name, device='pic32cm5164jh01048', revision=2,
        is_stress_scenario=stress, commands_ns=deepcopy(times),
        source=(dict(document='DS60001632H', section='46.29 Table 46-36, NVM_7/NVM_11 and note 2',
            url='https://ww1.microchip.com/downloads/aemDocuments/documents/MCU32/ProductDocuments/DataSheets/PIC32CM-JH00-JH01-Family-Data-Sheet-DS60001632.pdf',
            conditions='VDDIO = 3.3 V; table operating conditions apply.',
            qualification='Timing values are based on simulation, not covered by test or characterization.') if stress else
            dict(evidence='models/evidence/jh01-nvm-timing-2026-11-14.json',
                 qualification='Location-specific observations on one C0 board, not per-cell/PVT timing.')),
        limitations=['Fixed command durations do not model the observed cell/payload/PVT completion distribution.',
            'Scenario inputs are applied to main/data arrays and empty writes; this does not establish per-array electrical limits or characterization.',
            'A stress-scenario pass proves only the exercised firmware checks, not hardware timing equivalence or electrical qualification.'])
    if not legacy and not stress:
        result['source']['main_empty_evidence'] = 'models/evidence/jh01-main-empty-fastpath-2026-11-16.json'
    return result


def receipt(selected, repl):
    if selected is None:
        return None
    return dict(profile=deepcopy(selected), platform_sha256=hashlib.sha256(repl.read_bytes()).hexdigest(),
        configuration_verified=True,
        verification='Unchanged generated platform loaded with readonly NVM constructor timing arguments; not a hardware timing attestation.')
