# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""Write board.json: the PIC32CM1216MC00048 (TQFP-48) minimum-system board.

Where each thing comes from:

* The support circuit (decoupling, VDDANA bead, VDDCORE capacitors, reset
  RC and switch, SWCLK pull-up, debug header) is read from the chip's
  support-circuit record, tools/pp_web/chips/support/pic32cm1216mc00048.json,
  which cites DS60001638E (PIC32CM MC00 Family Data Sheet, revision E),
  chapter 46 "Schematic Checklist", item by item. Nothing here restates a
  value: each part carries the record's own "source" text.
* The pinout is the chip catalog's (tools/pp_web/chips/catalog.json), which
  cites the same data sheet's pinout chapter and the device pack's ATDF.
* The board's own parts are not in the checklist and say so: a supply
  header, a UART header, one LED with its resistor and one push button.
  Their pins are the ones the PIC32CM MC00 Curiosity Pro uses (EV15N46A
  user guide DS70005440A: LED0 on PA24, active low; SW0 on PA25 to ground;
  virtual COM port on SERCOM0, PA06 transmit and PA07 receive), so that
  firmware/hello's image for that kit runs on this board unchanged.
* Footprints are named, not chosen by value: KiCad library names resolved
  at build time from eda/library/kicad-footprints.
* Placement is by hand (the table below), on a 0.25 mm grid.

No fabricator part numbers are given: none were verified against a
fabricator's catalogue, and an unverified number in a BOM is worse than an
empty cell. The MCU's orderable part number is the record's.

    py eda/examples/mc00_minimum/make_board.py        # rewrites board.json
"""
import hashlib
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
RECORD = ROOT / 'tools/pp_web/chips/support/pic32cm1216mc00048.json'
CATALOG = ROOT / 'tools/pp_web/chips/catalog.json'

FOOTPRINT = {
    'capacitor': 'Capacitor_SMD:C_0805_2012Metric',
    'resistor': 'Resistor_SMD:R_0805_2012Metric',
    'ferrite_bead': 'Inductor_SMD:L_0805_2012Metric',
    'led': 'LED_SMD:LED_0805_2012Metric',
    'button': 'Button_Switch_THT:SW_PUSH_6mm',
    'debug': 'Connector_PinHeader_1.27mm:PinHeader_2x05_P1.27mm_Vertical_SMD',
    'header4': 'Connector_PinHeader_2.54mm:PinHeader_1x04_P2.54mm_Vertical',
    'header2': 'Connector_PinHeader_2.54mm:PinHeader_1x02_P2.54mm_Vertical',
    'mcu': 'Package_QFP:TQFP-48_7x7mm_P0.5mm',
}
# Two-terminal parts: the record's terminal names to pad numbers. The LED
# footprint's pad 1 is the cathode.
PADS = {'capacitor': {'a': '1', 'b': '2'}, 'resistor': {'a': '1', 'b': '2'},
        'ferrite_bead': {'a': '1', 'b': '2'}, 'led': {'a': '2', 'k': '1'},
        'button': {'a': '1', 'b': '2'}}

BOARD_MM = (44.0, 34.0)
MCU_AT = (22.0, 17.0)
EXTRA = 'Not in the data sheet checklist: this board\'s own part. '
KIT = 'Pin as on the PIC32CM MC00 Curiosity Pro (EV15N46A user guide DS70005440A)'

# Placement by hand: reference -> (x, y, rotation[, reference text x, y, angle]).
PLACE = {
    'U1': (22.0, 17.0, 0, -6.0, 6.25, 0),
    # VDDIN (pin 44), VDDCORE (43), GND (42): top edge of the chip
    'C2': (19.25, 9.75, 180), 'C8': (22.75, 9.75, 0), 'C7': (22.75, 6.25, 0),
    # VDDIO pin 17 / GND 18: bottom edge; VDDIO pin 36 / GND 35: right edge
    'C3': (21.5, 24.5, 0), 'C4': (29.5, 14.5, 90),
    # VDDANA (6) / GNDANA (5): left edge, with its bead and bulk capacitor
    'C6': (14.5, 16.5, 270), 'C5': (11.0, 16.5, 270), 'FB1': (11.0, 20.75, 0),
    # supply entry and bulk
    'J3': (3.5, 28.0, 0), 'C1': (7.5, 29.0, 90),
    # reset: pull-up, filter, series resistor, switch
    'R2': (30.0, 9.5, 90), 'C9': (33.25, 9.5, 90), 'R3': (36.5, 9.5, 90),
    'SW1': (35.0, 1.75, 0, -3.0, 2.25, 0),
    # debug header and the SWCLK pull-up
    'J1': (11.0, 6.0, 0), 'R1': (16.75, 5.5, 90),
    # UART header, LED, user button
    'J2': (3.5, 12.0, 0),
    'D1': (35.0, 17.0, 0), 'R4': (39.0, 17.0, 0),
    'SW2': (34.25, 25.5, 0),
}


def value_text(part):
    value = part.get('value') or {}
    if 'farads' in value:
        f = value['farads']
        for unit, scale in (('uF', 1e-6), ('nF', 1e-9), ('pF', 1e-12)):
            if f >= scale * 0.999:
                return f'{round(f / scale, 3):g}{unit}'
    if 'ohms' in value:
        r = value['ohms']
        return f'{r / 1000:g}k' if r >= 1000 else f'{r:g}R'
    if part['type'] == 'ferrite_bead':
        spec = part['spec']
        return f"bead {spec['ohms_at_100_mhz']}R@100MHz"
    return part.get('part') or part['type']


def main():
    record_bytes = RECORD.read_bytes()
    record = json.loads(record_bytes)
    # A checkout may give the record either line ending; the hash is of its LF form.
    record_hash = hashlib.sha256(record_bytes.replace(bytes([13, 10]), bytes([10]))).hexdigest()
    chip = next(c for c in json.loads(CATALOG.read_text(encoding='utf8')) if c['device'] == record['device'])
    pad_names = chip['pins']                       # index 0 is pin 1
    doc = next(iter(record['documents']))
    net_of_pad = {}
    for name, net in record['nets'].items():
        for pad in net.get('pads', []):
            net_of_pad[pad] = name

    parts = []
    counters = {}

    def add(prefix, kind, footprint, value, pins, source, **more):
        counters[prefix] = counters.get(prefix, 0) + 1
        ref = f'{prefix}{counters[prefix]}'
        x, y, rot, *text = PLACE[ref]
        part = {'ref': ref, 'value': value, 'kind': kind, 'footprint': FOOTPRINT[footprint],
                'source': source, 'at': [x, y], 'rotation': rot, 'pins': pins, **more}
        if text:
            part['reference_at'] = text
        parts.append(part)
        return ref

    # The MCU: every pad a pin; supply pads typed for the ERC.
    def pin_type(pad):
        if pad == 'VDDCORE':
            return 'power_out'       # the internal regulator's output: decoupled, never fed
        if pad.startswith(('VDD', 'GND')):
            return 'power_in'
        return 'input' if pad == 'RESET_N' else 'bidirectional'

    board_nets = {'PA24': 'LED0', 'PA25': 'SW0', 'PA06': 'UART_TX', 'PA07': 'UART_RX'}
    mcu_pins = []
    for i, pad in enumerate(pad_names):
        net = net_of_pad.get(pad) or board_nets.get(pad)
        pin = {'number': str(i + 1), 'name': pad, 'type': pin_type(pad)}
        if net:
            pin['net'] = net
        mcu_pins.append(pin)
    orderable = record['packages']['TQFP48']['orderable'][0]
    add('U', 'mcu', 'mcu', record['device'].upper(), mcu_pins,
        f"{doc} chapter 4 (48-pin TQFP pinout); {record['packages']['TQFP48']['source']}",
        manufacturer='Microchip Technology', mpn=orderable,
        description='32-bit Arm Cortex-M0+ MCU, 5 V, TQFP-48')

    # The data sheet's support circuit, part by part, from the record.
    for part in record['parts']:
        copies = sum(1 for pad in pad_names if pad == part['each']) if part.get('each') else 1
        for _ in range(copies):
            if part['type'] == 'connector':
                pins = [{'number': n, 'net': net, 'type': 'passive'} for n, net in part['pins'].items()]
                pins += [{'number': n, 'type': 'passive', 'no_connect': True} for n in part['not_connected']]
                add(part['prefix'], 'connector', 'debug', 'Cortex Debug 2x5 1.27mm', pins, part['source'],
                    description=part['role'])
                continue
            pads = PADS[part['type']]
            pins = [{'number': pads[t], 'net': net, 'type': 'passive'} for t, net in part['pins'].items()]
            add(part['prefix'], part['type'], part['type'], value_text(part), pins, part['source'],
                description=part['role'])

    # This board's own parts.
    add('J', 'connector', 'header4', 'UART 1x4 2.54mm',
        [{'number': '1', 'net': 'GND'}, {'number': '2', 'net': 'UART_TX'},
         {'number': '3', 'net': 'UART_RX'}, {'number': '4', 'net': 'VDD'}],
        EXTRA + KIT + ': SERCOM0, PA06 transmit, PA07 receive.', description='UART header: GND, TX, RX, VDD')
    add('J', 'connector', 'header2', 'Supply 1x2 2.54mm',
        [{'number': '1', 'net': 'VDD', 'type': 'power_out'}, {'number': '2', 'net': 'GND', 'type': 'power_out'}],
        EXTRA + f"The supply enters here: 2.7 V to 5.5 V ({record['nets']['VDD']['source']}).",
        description='Supply header: VDD, GND')
    add('D', 'led', 'led', 'LED',
        [{'number': '2', 'name': 'A', 'net': 'LED0_A'}, {'number': '1', 'name': 'K', 'net': 'LED0'}],
        EXTRA + KIT + ': LED0 on PA24, lit when the pin is low.', description='User LED, active low')
    add('R', 'resistor', 'resistor', '1k',
        [{'number': '1', 'net': 'VDD'}, {'number': '2', 'net': 'LED0_A'}],
        EXTRA + 'LED series resistor; 1 kohm is this board\'s choice (about 1 to 3 mA from 3.3 V to 5 V).',
        description='LED series resistor')
    add('SW', 'button', 'button', 'SW_PUSH_6mm',
        [{'number': '1', 'net': 'SW0'}, {'number': '2', 'net': 'GND'}],
        EXTRA + KIT + ': SW0 on PA25 to ground, the pin\'s internal pull-up enabled by firmware.',
        description='User button')

    board = {
        'schema': 1,
        'name': 'MC00 minimum system',
        'id': '6d633030-6d69-4e69-8d75-6d2d626f6172',
        'notes': [
            'Written by make_board.py; edit that, not this.',
            f"Support circuit: {RECORD.relative_to(ROOT).as_posix()} (sha256 of its text with LF line ends {record_hash}), which cites {doc}: {record['documents'][doc]['used']}.",
            'Board parts beyond the checklist (J2, J3, D1, R4, SW2) follow the PIC32CM MC00 Curiosity Pro pin choices so that its hello image runs here.',
        ],
        'outline': [[0, 0], [BOARD_MM[0], 0], [BOARD_MM[0], BOARD_MM[1]], [0, BOARD_MM[1]]],
        'thickness': 1.6,
        'net_classes': [
            {'name': 'Default', 'clearance': 0.2, 'track_width': 0.2, 'via_diameter': 0.6, 'via_drill': 0.3},
            {'name': 'Power', 'clearance': 0.2, 'track_width': 0.3, 'via_diameter': 0.6, 'via_drill': 0.3,
             'nets': ['VDD', 'GND', 'VDDANA', 'VDDCORE']},
        ],
        'parts': parts,
    }
    text = json.dumps(board, indent=1, ensure_ascii=True) + '\n'
    (HERE / 'board.json').write_text(text, encoding='ascii', newline='\n')
    print(f"{len(parts)} parts, {len({p.get('net') for part in parts for p in part['pins']} - {None})} nets -> board.json")


if __name__ == '__main__':
    main()
