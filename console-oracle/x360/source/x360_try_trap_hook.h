/* Xbox 360 libxenon hardware "try / catch" exception recovery hook. */
#pragma once
#include <stdint.h>
#include "oracle_common.h"

#ifdef __cplusplus
extern "C" {
#endif

void x360_install_try_trap_handlers(void);

#ifdef __cplusplus
}
#endif
