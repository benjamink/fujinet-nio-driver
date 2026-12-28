#include "doctest.h"

extern "C" {
#include "nio_clock_protocol.h"
}

#include <cstdint>
#include <string>
#include <vector>

namespace {

std::vector<std::uint8_t> timezone_reply(const std::string &tz)
{
  std::vector<std::uint8_t> r = {NIO_CLOCK_VERSION, static_cast<std::uint8_t>(tz.size())};
  r.insert(r.end(), tz.begin(), tz.end());
  r.push_back(0);
  return r;
}

bool is_set(const std::vector<std::uint8_t> &r)
{
  return nio_clock_timezone_is_set(r.data(), static_cast<std::uint16_t>(r.size()));
}

bool parse(const std::vector<std::uint8_t> &r, nio_clock_time_t *t)
{
  return nio_clock_parse_time(r.data(), static_cast<std::uint16_t>(r.size()), t);
}

} // namespace

TEST_CASE("NIO clock tells a chosen timezone from the firmware's default")
{
  CHECK(is_set(timezone_reply("EST5EDT,M3.2.0,M11.1.0")));
  CHECK(is_set(timezone_reply("UTC0")));
  CHECK_FALSE(is_set(timezone_reply("UTC")));
  CHECK_FALSE(is_set(timezone_reply("")));

  auto truncated = timezone_reply("EST5EDT");
  truncated.resize(5);
  CHECK_FALSE(is_set(truncated));
  CHECK_FALSE(is_set({}));
}

TEST_CASE("NIO clock reads the simple time format")
{
  nio_clock_time_t t{};
  REQUIRE(parse({1, 0, 20, 26, 12, 23, 17, 5, 59}, &t));
  CHECK(t.year == 2026);
  CHECK(t.month == 12);
  CHECK(t.day == 23);
  CHECK(t.hour == 17);
  CHECK(t.minute == 5);
  CHECK(t.second == 59);
}

TEST_CASE("NIO clock refuses an unset clock and malformed replies")
{
  nio_clock_time_t t{};
  CHECK_FALSE(parse({1, 0, 19, 70, 1, 1, 0, 0, 7}, &t));
  CHECK_FALSE(parse({1, 0, 21, 0, 1, 1, 0, 0, 0}, &t));
  CHECK_FALSE(parse({1, 0, 20, 26, 12, 23, 17, 5}, &t));
  CHECK_FALSE(parse({2, 0, 20, 26, 12, 23, 17, 5, 59}, &t));
  CHECK_FALSE(parse({1, 2, 20, 26, 12, 23, 17, 5, 59}, &t));
}
