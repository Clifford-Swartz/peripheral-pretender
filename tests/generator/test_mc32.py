"""One-bank PORT must retain indexed reset/alias semantics."""
def test_single_bank_port(ds_all):
    ds = next(d for d in ds_all if d.device.name == "PIC32CM1216MC00032")
    port = ds.ip("PORT").view("")
    assert port.reg("GROUP[0].DIR").offset == 0
    alias = port.reg("GROUP[0].DIRSET")
    assert port.regs[alias.alias_index].name == "GROUP[0].DIR"
    assert port.reg("GROUP[0].PINCFG").count == 32
    assert all("GROUP[1]" not in r.name for r in port.regs)
