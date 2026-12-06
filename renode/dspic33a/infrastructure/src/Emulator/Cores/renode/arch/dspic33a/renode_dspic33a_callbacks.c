//
// Peripheral Pretender: a personal project. AI-assisted code; not for
// submission upstream. MIT License, as the rest of this directory
// (Renode's glue between tlib and PP_Dspic33aCpu).
//
#include "arch_callbacks.h"
#include "renode_imports.h"

EXTERNAL_AS(void, Dspic33aEvent, tlib_dspic33a_event, int32_t, int32_t)
