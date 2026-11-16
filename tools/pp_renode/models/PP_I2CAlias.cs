//
// Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
//
// A device that answers more than one I2C address (an MCP79411's RTCC at
// 0x6F and its EEPROM at 0x57; an AT24CM02 with A17:A16 in the address; an
// SSD1306 whose SA0 pin picks 0x3C or 0x3D). pp-qemu's models take the
// address at START (I2CSlaveClass.match_and_add); here a bus's device has
// one address (IPP_I2CDevice), so the device implements
// IPP_I2CMultiAddress and the platform registers a PP_I2CAlias at each of
// its other addresses:
//
//   ext1_rtc6: Miscellaneous.PP_Mcp7941x @ sercom2 0x6F
//   ext1_rtc6_57: Miscellaneous.PP_I2CAlias @ sercom2 0x57
//       device: ext1_rtc6
//       address: 0x57
//
// The alias passes START on with its address (the device may NACK it: an
// SSD1306 answers only the address SA0 selects) and everything else as it
// is. The device's own I2CStart() is I2CStartAt(I2CAddress, read).
//

using Antmicro.Renode.Core;

namespace Antmicro.Renode.Peripherals.Miscellaneous
{
    public interface IPP_I2CMultiAddress : IPP_I2CDevice
    {
        // START to @address, one of the device's (false: NACK)
        bool I2CStartAt(int address, bool read);
    }

    public class PP_I2CAlias : IPP_I2CDevice
    {
        public PP_I2CAlias(IPP_I2CMultiAddress device, int address)
        {
            this.device = device;
            I2CAddress = address;
        }

        public int I2CAddress { get; }

        public bool I2CStart(bool read) => device.I2CStartAt(I2CAddress, read);

        public bool I2CSend(byte data) => device.I2CSend(data);

        public byte I2CRecv() => device.I2CRecv();

        public void I2CNack() => device.I2CNack();

        public void I2CStop() => device.I2CStop();

        // The device is reset with the machine, as a peripheral of its own
        public void Reset() { }

        private readonly IPP_I2CMultiAddress device;
    }
}
