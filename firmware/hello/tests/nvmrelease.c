/* Same row-state experiment, gated before any NVM command by fresh UART input.
 * Both host acquisition policies run this one image; timings are unchanged. */
#define PP_NVM_HISTORY_CHALLENGE 1
#include "nvmhist.c"
