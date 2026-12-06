//
// Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
//
// Microchip MCP4725 12-bit DAC with Non-Volatile EEPROM and I2C Interface
// (DS22039D) for Renode.
//
// Supports both Peripheral Pretender's IPP_I2CDevice (PP_Sercom / PP_SamBus)
// and standard Renode II2CPeripheral (Write / Read / FinishTransmission).
//
// I2C write modes (DS22039D Section 6.1):
//   Fast mode (2 bytes):        [0, 0, PD1, PD0, D11..D8], [D7..D0]
//   Write DAC (3 bytes):        [0x40 | (PD << 1)], [D11..D4], [D3..D0, 0, 0, 0, 0]
//   Write DAC+EEPROM (3 bytes): [0x60 | (PD << 1)], [D11..D4], [D3..D0, 0, 0, 0, 0]
//
// I2C 5-byte readback (DS22039D Section 6.2):
//   Byte 0: [RDY=1, POR=1, 0, 0, 0, PD1, PD0, 0]
//   Byte 1: DAC[11:4]
//   Byte 2: DAC[3:0] << 4
//   Byte 3: [0, EEP_PD1, EEP_PD0, 0, EEP_D11..EEP_D8]
//   Byte 4: EEP_D7..EEP_D0
//

using System;
using Antmicro.Renode.Core;
using Antmicro.Renode.Exceptions;
using Antmicro.Renode.Peripherals.I2C;

namespace Antmicro.Renode.Peripherals.Miscellaneous
{
    public class PP_Mcp4725 : PP_PadDevice, IPP_I2CDevice, II2CPeripheral
    {
        public PP_Mcp4725(IMachine machine, int address = 0x60, double vrefMillivolts = 3300.0,
            int voutPin = -1, string port = "port") : base(machine, port)
        {
            I2CAddress = address;
            this.vrefMillivolts = vrefMillivolts;
            this.voutPin = voutPin;
            eepromValue = 0;
            eepromPowerDown = 0;
            Reset();
        }

        public int I2CAddress { get; }

        public double VrefMillivolts
        {
            get => vrefMillivolts;
            set
            {
                if(value < 0.0 || double.IsNaN(value) || double.IsInfinity(value))
                {
                    throw new RecoverableException("VrefMillivolts must be non-negative");
                }
                vrefMillivolts = value;
                UpdateAnalogOutput();
            }
        }

        public double OutputMillivolts =>
            powerDown != 0 ? 0.0 : (vrefMillivolts * dacValue) / 4096.0;

        public ushort DacValue => dacValue;

        public ushort EepromValue => eepromValue;

        public byte PowerDownMode => powerDown;

        // Power-on / Reset loads DAC register from EEPROM
        public override void Reset()
        {
            dacValue = eepromValue;
            powerDown = eepromPowerDown;
            rxCount = 0;
            rdIdx = 0;
            UpdateAnalogOutput();
        }

        protected override void OnConnect()
        {
            UpdateAnalogOutput();
        }

        // -- IPP_I2CDevice -----------------------------------------------------

        public bool I2CStart(bool read)
        {
            if(read) rdIdx = 0;
            else rxCount = 0;
            return true;
        }

        public bool I2CSend(byte data)
        {
            rxBuf[rxCount++] = data;
            var cmd = rxBuf[0];

            if((cmd & 0xC0) == 0x00)
            {
                // Fast Mode Write: 2 bytes per sample (can repeat)
                if(rxCount == 2)
                {
                    powerDown = (byte)((rxBuf[0] >> 4) & 0x03);
                    dacValue = (ushort)(((rxBuf[0] & 0x0F) << 8) | rxBuf[1]);
                    UpdateAnalogOutput();
                    rxCount = 0;
                }
            }
            else if((cmd & 0xE0) == 0x40 || (cmd & 0xE0) == 0x60)
            {
                // Write DAC (0x40) or Write DAC + EEPROM (0x60): 3 bytes
                if(rxCount == 3)
                {
                    powerDown = (byte)((rxBuf[0] >> 1) & 0x03);
                    dacValue = (ushort)((rxBuf[1] << 4) | ((rxBuf[2] >> 4) & 0x0F));
                    if((cmd & 0xE0) == 0x60)
                    {
                        eepromPowerDown = powerDown;
                        eepromValue = dacValue;
                    }
                    UpdateAnalogOutput();
                    rxCount = 0;
                }
            }
            else
            {
                rxCount = 0;
            }
            return true;
        }

        public byte I2CRecv()
        {
            byte val;
            switch(rdIdx % 5)
            {
                case 0:
                    // RDY=1 (bit 7), POR=1 (bit 6), PD1:PD0 in bits [2:1]
                    val = (byte)(0xC0 | ((powerDown & 0x03) << 1));
                    break;
                case 1:
                    val = (byte)((dacValue >> 4) & 0xFF);
                    break;
                case 2:
                    val = (byte)((dacValue & 0x0F) << 4);
                    break;
                case 3:
                    val = (byte)(((eepromPowerDown & 0x03) << 5) | ((eepromValue >> 8) & 0x0F));
                    break;
                default:
                    val = (byte)(eepromValue & 0xFF);
                    break;
            }
            rdIdx++;
            return val;
        }

        public void I2CNack() { }

        public void I2CStop()
        {
            rxCount = 0;
        }

        // -- II2CPeripheral ----------------------------------------------------

        public void Write(byte[] data)
        {
            if(data == null || data.Length == 0) return;
            I2CStart(false);
            for(var i = 0; i < data.Length; i++)
            {
                if(!I2CSend(data[i])) break;
            }
        }

        public byte[] Read(int count = 1)
        {
            var result = new byte[Math.Max(0, count)];
            I2CStart(true);
            for(var i = 0; i < result.Length; i++)
            {
                result[i] = I2CRecv();
            }
            I2CNack();
            return result;
        }

        public void FinishTransmission()
        {
            I2CStop();
        }

        private void UpdateAnalogOutput()
        {
            DriveMv(voutPin, (int)Math.Round(OutputMillivolts));
        }

        private readonly int voutPin;
        private readonly byte[] rxBuf = new byte[4];
        private double vrefMillivolts;
        private ushort dacValue, eepromValue;
        private byte powerDown, eepromPowerDown;
        private int rxCount, rdIdx;
    }
}
