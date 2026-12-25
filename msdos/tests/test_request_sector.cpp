#include "doctest.h"

#include <cstdint>
#include <cstring>

#include "request_sector.h"

namespace {

// DOS request lengths: the short form ends at the volume ID pointer.
constexpr std::uint8_t kShortRequest = 22;
constexpr std::uint8_t kLongRequest = 30;

std::uint32_t sector_of(std::uint8_t length, std::uint16_t sector, std::uint32_t sector_32)
{
  SYSREQ req;
  std::memset(&req, 0, sizeof(req));
  req.length = length;
  req.io.start_sector = sector;
  req.io.start_sector_32 = sector_32;
  return request_sector(&req);
}

} // namespace

TEST_CASE("a long request with a 16-bit sector ignores the unset 32-bit field")
{
  CHECK(sector_of(kLongRequest, 0, 0xDEADBEEF) == 0);
  CHECK(sector_of(kLongRequest, 19, 0xDEADBEEF) == 19);
  CHECK(sector_of(kLongRequest, 0xFFFE, 0xDEADBEEF) == 0xFFFE);
}

TEST_CASE("FFFFh in a long request selects the 32-bit sector")
{
  CHECK(sector_of(kLongRequest, 0xFFFF, 0xFFFF) == 0xFFFF);
  CHECK(sector_of(kLongRequest, 0xFFFF, 70000) == 70000);
}

TEST_CASE("a short request has only the 16-bit sector")
{
  CHECK(sector_of(kShortRequest, 19, 0xDEADBEEF) == 19);
  CHECK(sector_of(kShortRequest, 0xFFFF, 0xDEADBEEF) == 0xFFFF);
}
