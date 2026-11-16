//
// Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
//
// The target side of a debugger's data gateway (EDBG DGI) on a board's
// I2C bus, as pp-qemu's mchp-edbg-dgi-i2c answers without a host session:
// its own address only (the general call goes unanswered, silicon), every
// byte acknowledged, reads 0. A firmware scanning the bus finds it, as on
// the board. Placed by board.json ("dgi": {"i2c": ...}) on its SERCOM at
// its address.
//

using Antmicro.Renode.Core;

namespace Antmicro.Renode.Peripherals.Miscellaneous
{
    public class PP_DgiTarget : IPP_I2CDevice
    {
        public PP_DgiTarget(IMachine machine, int address = 0x28)
        {
            I2CAddress = address;
        }

        public int I2CAddress { get; }

        public bool I2CStart(bool read) => true;

        public bool I2CSend(byte data) => true;

        public byte I2CRecv() => 0x00;

        public void I2CNack() { }

        public void I2CStop() { }

        public void Reset() { }
    }
}
