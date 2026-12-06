/*
 * Microchip dsPIC33A callbacks into the emulator (Renode [Export] methods).
 *
 * Peripheral Pretender: a personal project. AI-assisted code; not for
 * submission upstream. LGPL-2.1-or-later, as tlib.
 */
#pragma once

#include <stdint.h>

void tlib_dspic33a_event(int32_t event, int32_t arg);
