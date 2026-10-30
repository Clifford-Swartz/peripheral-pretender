//
// Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
//
// DIVAS (U2258) for Renode: a port of the DIVAS of pp-qemu's
// hw/misc/mchp_sysctrl.c. Operations complete at once (STATUS.BUSY stays
// 0): a DIVISOR write divides (DS 21.5.4.3-21.5.4.5; by zero sets DBZ and
// gives 0, remainder DIVIDEND; INT_MIN / -1 gives INT_MIN without a flag),
// a SQRNUM write takes the integer square root and its remainder.
//

using Antmicro.Renode.Core;

namespace Antmicro.Renode.Peripherals.Miscellaneous
{
    public class PP_Divas : PP_RegBlock
    {
        public PP_Divas(IMachine machine, string table, long size = 0x400)
            : base(machine, table, size)
        {
        }

        private void Result(uint result, uint rem)
        {
            SetReg32("RESULT", result);
            SetReg32("REM", rem);
        }

        private void Divide()
        {
            uint dividend = Reg32("DIVIDEND"), divisor = Reg32("DIVISOR");
            int sdividend = (int)dividend, sdivisor = (int)divisor;
            if(divisor == 0)
            {
                SetReg32("STATUS", Reg32("STATUS") | Mask("STATUS", "DBZ"));
                Result(0, dividend);
            }
            else if(Field("CTRLA", "SIGNED") == 0)
            {
                Result(dividend / divisor, dividend % divisor);
            }
            else if(sdividend == int.MinValue && sdivisor == -1)
            {
                Result(unchecked((uint)int.MinValue), 0);   // no flag
            }
            else
            {
                Result((uint)(sdividend / sdivisor), (uint)(sdividend % sdivisor));
            }
        }

        // Integer square root, one result bit per step
        private static uint Isqrt(uint x)
        {
            uint root = 0;
            for(var bit = 1u << 30; bit != 0; bit >>= 2)
            {
                if(x >= root + bit)
                {
                    x -= root + bit;
                    root = (root >> 1) + bit;
                }
                else
                {
                    root >>= 1;
                }
            }
            return root;
        }

        protected override void PostWrite(Reg r, int idx, uint oldValue, uint written, uint we)
        {
            if(r.Name == "DIVISOR")
            {
                Divide();
            }
            else if(r.Name == "SQRNUM")
            {
                var num = Reg32("SQRNUM");
                var root = Isqrt(num);
                Result(root, num - root * root);
            }
        }
    }
}
