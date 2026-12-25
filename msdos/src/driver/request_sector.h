#ifndef _REQUEST_SECTOR_H
#define _REQUEST_SECTOR_H

#include "sys_hdr.h"

/* The 32-bit sector counts only when the 16-bit one is FFFFh. FreeDOS always sends the
 * long request, and leaves the 32-bit field unset for a sector that fits 16 bits. */
static uint32_t request_sector(SYSREQ far *req)
{
  if (req->length > 22 && req->io.start_sector == 0xFFFF)
    return req->io.start_sector_32;
  return req->io.start_sector;
}

#endif /* _REQUEST_SECTOR_H */
