#ifndef _BUSY_H
#define _BUSY_H

#include <stdint.h>

/* Requests reach the driver from DOS (Interrupt) and from INT F5, and either can interrupt the
 * other: a TSR may call INT F5 during a disk transfer, or read a disk while a program is inside
 * INT F5, which DOS does not know about. They share the UART, the NIO buffers and the driver's
 * stack, so only one may be in progress. The one that comes second is refused, not queued: it
 * runs on top of the first, which cannot finish until it returns. */
extern uint8_t driver_busy;

/* XCHG is a single instruction, so no interrupt can come between the test and the set. */
extern uint8_t exchange_byte(uint8_t *flag, uint8_t value);
#pragma aux exchange_byte = "xchg al, [bx]" __parm[__bx][__al] __value[__al] __modify[__al];

/* Nonzero when the driver is now the caller's, who must call driver_release() when done. */
#define driver_claim() (exchange_byte(&driver_busy, 1) == 0)
#define driver_release() ((void) exchange_byte(&driver_busy, 0))

#endif /* _BUSY_H */
