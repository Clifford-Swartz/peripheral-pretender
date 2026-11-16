/* Checked C0 TC/ALTTC and event subset. ALT2 remains a failing diagnostic
 * in APP=cclx and is not part of this acceptance case. */
#define PP_CCL_CASE "cclevent"
#define PP_CCL_ALT2_DIAGNOSTIC 0
#include "cclx.c"
