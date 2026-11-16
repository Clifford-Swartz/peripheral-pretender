# JH01 C0 DSU/PAC and memory source review

Exact target: EV29G58A, PIC32CM5164JH01048 C0, DID `0x11060202`.
Sources are DS60001632H chapters 12, 13, 26 and 45, exact DFP 1.3.221,
and DS80001000H 2.7.1/4.3.1/4.3.2. The board mode plan retains their hashes.
The four new reviews bring the source inventory to 40 instances and 657
prospective entries. NVMCTRL's five prior manual mode IDs/scopes are retained;
CCL's four manual entries remain outside that catalog count.

## Repeatable DSU test

The generated exact-DID header gates `APP=dsucheck`. The C0 standard manifest
includes it. It checks a literal CRC32 known answer (`123456789` followed by
three zero bytes, raw result `0x882AA7CB`), 144 initialized SRAM vectors over
four seeds, offsets and nine aligned lengths, immutable flash CRC and split
continuation. A separate bitwise implementation supplies expected results.
No flash/data-flash programming, chip erase, security or fuse command is used.

DSU starts PAC-protected at PERID33. The first retained experiment omitted
unprotection: hardware ignored CRC setup/command writes, while the model
incorrectly accepted them. Mailbox checks already passed on hardware.
The fixture now conditionally clears this reversible protection and restores
its previous state. It preserves other PAC bits and clears its own error flag.
It requires no existing DSU error/reset-extension, mailbox dirty state or
enabled PAC error interrupt, so it does not consume an active peer's messages.

The test deliberately re-protects DSU and confirms ADDR/LENGTH/DATA/CRC writes
are rejected with PAC.INTFLAGB.DSU. DCC0/1 remain usable: 16 patterns across
each of four internal/external write/read combinations on both channels
(128 mailbox vectors). Status reads preserve dirty; DCC reads consume it.
Data, setup fields, flags and protection are restored and checked.

Hardware also advances ADDR and consumes LENGTH after CRC. The follow-up
adds explicit end-address/remaining-length checks, plus the HPE initial state
while SWD is preserved. The final original-model run failed 366 checks while
the physical board passed. Its unchanged ELF is retained for correction tests.
The earlier fixture failure and intermediate 363-check model failure remain
separate evidence, not passing records.

## Model correction and scope

Only exact-part C0 with DSU U2209 3.0.0 enables `observedC0Access`.
It maps offsets 0x100..0x1FF to the service registers, implements DCC dirty
side effects, checks PAC before register/SWRST effects, and advances CRC
setup fields. HPE's documented initial bit is corrected in this table.
The base register model's access hooks default to unchanged behavior.
Other parts/revisions retain their prior DSU behavior. PAC supplies status
and error attribution; this does not implement protection for every consumer.

Debug-probe presence and initial mailbox data differ between hardware and a
standalone simulator. Acceptance checks state restoration, not byte-equal
UART or an invented attached debugger. CRC duration remains instantaneous
in the model; this is not cycle/timing, busy/retrigger or reset-abort evidence.

External-window CPU mailbox access is tested. External restricted full-array/
data-flash CRC, reserved AMOD, narrow mailbox accesses, actual debugger peer
exchange, debug-master PAC bypass, dirty/read/write races, reset retention,
clock/sleep behavior and full DSU/PAC qualification remain work. A source
review or generic register storage does not qualify those paths.

## Other reviewed memory behavior

MCRAMC exists only on 5164/2532 variants. Reset SRAM/ECC is not valid initialized
data: owned scratch must receive 32-bit stores before narrow access. Fault
injection needs a dummy FLTCTRL read after configuration; disable injection
before corrected reads so writeback does not inject again. Single errors scrub
the word; double errors return an AHB error. DS80001000H2.7.1 makes INTSTA PAC
protected despite the normal register-property expectation. These new plans
do not claim new MCRAMC functional passes.

NVMCTRL's existing ECC/command/nominal-timing evidence keeps its scope. The new
inventory expands remaining access/master/fetch/cache/clock/power/reset and
configuration modes without promoting them. DS80001000H4.3.1 says debugger
reads at DBGECC1/3 unexpectedly correct single errors; 4.3.2 says CPU DBGCTRL
writes are discarded with an error. Configuration/security programming stays
excluded; read-only/offline work remains feasible.
