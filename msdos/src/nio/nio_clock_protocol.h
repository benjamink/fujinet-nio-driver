#ifndef FUJINET_NIO_DRIVER_MSDOS_NIO_CLOCK_PROTOCOL_H
#define FUJINET_NIO_DRIVER_MSDOS_NIO_CLOCK_PROTOCOL_H

#include "nio_protocol.h"
#include <nio.h>

#ifdef __cplusplus
extern "C" {
#endif

enum
{
  NIO_CLOCK_FORMAT_SIMPLE = 0x00, /* century, year, month, day, hour, minute, second */
  NIO_CLOCK_FORMAT_REQUEST_SIZE = 2,
  NIO_CLOCK_TIME_RESPONSE_SIZE = 9,
  NIO_CLOCK_RESPONSE_MAX_SIZE = 67 /* timezone: version, length, 64 characters, NUL */
};

typedef struct
{
  uint16_t year;
  uint8_t month;
  uint8_t day;
  uint8_t hour;
  uint8_t minute;
  uint8_t second;
} nio_clock_time_t;

/* False for "UTC", what the firmware reports until a timezone has been chosen. */
bool nio_clock_timezone_is_set(const uint8_t NIO_PROTO_PTR *resp, uint16_t payload_length);

/* Reads a NIO_CLOCK_FORMAT_SIMPLE reply. False if it is malformed or from a clock that has not been
   set yet: an ESP32 counts from 1970 until it has network time. */
bool nio_clock_parse_time(const uint8_t NIO_PROTO_PTR *resp,
                          uint16_t payload_length,
                          nio_clock_time_t NIO_PROTO_PTR *time);

#ifdef __cplusplus
}
#endif

#endif /* FUJINET_NIO_DRIVER_MSDOS_NIO_CLOCK_PROTOCOL_H */
