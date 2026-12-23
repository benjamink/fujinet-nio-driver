#include "nio_clock_protocol.h"

#define CLOCK_FIRST_VALID_YEAR 2020
#define DOS_LAST_YEAR 2099

bool nio_clock_timezone_is_set(const uint8_t NIO_PROTO_PTR *resp, uint16_t payload_length)
{
  uint8_t len;

  if (payload_length < 2 || resp[0] != NIO_CLOCK_VERSION)
    return false;
  len = resp[1];
  if (!len || payload_length < (uint16_t) (2 + len))
    return false;
  return !(len == 3 && resp[2] == 'U' && resp[3] == 'T' && resp[4] == 'C');
}

bool nio_clock_parse_time(const uint8_t NIO_PROTO_PTR *resp,
                          uint16_t payload_length,
                          nio_clock_time_t NIO_PROTO_PTR *time)
{
  if (payload_length != NIO_CLOCK_TIME_RESPONSE_SIZE || resp[0] != NIO_CLOCK_VERSION ||
      resp[1] != NIO_CLOCK_FORMAT_SIMPLE)
    return false;

  time->year = (uint16_t) (resp[2] * 100 + resp[3]);
  time->month = resp[4];
  time->day = resp[5];
  time->hour = resp[6];
  time->minute = resp[7];
  time->second = resp[8];
  return time->year >= CLOCK_FIRST_VALID_YEAR && time->year <= DOS_LAST_YEAR;
}
