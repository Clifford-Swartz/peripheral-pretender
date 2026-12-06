/*
 * Microchip dsPIC33A weak callback defaults for tlib.
 *
 * Peripheral Pretender: a personal project. AI-assisted code; not for
 * submission upstream. LGPL-2.1-or-later, as tlib.
 */
#include "callbacks.h"
#include "arch_callbacks.h"

DEFAULT_VOID_HANDLER2(void tlib_dspic33a_event, int32_t event, int32_t arg)
