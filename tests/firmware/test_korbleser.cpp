// The reader and the basket without hardware: made-up answers of the module, and a clock that jumps.
// Built and run by tests/test_firmware.py.

#include <cstdio>
#include <cstdlib>
#include <functional>
#include <map>
#include <set>
#include <string>
#include <vector>

#include "basket.h"

using namespace esphome::korbleser;

static int failures = 0;
#define CHECK(condition) \
  do { \
    if (!(condition)) { \
      std::printf("%s:%d: %s: %s\n", __FILE__, __LINE__, current, #condition); \
      failures++; \
    } \
  } while (0)
static const char *current = "";

// Read from real tags, as posted in a forum: PC, EPC and CRC.
static const std::string LINE_A = "3000E280691500004028EF335E5CCB36";
static const std::string LINE_B = "3000E28011606000020786EDD9E6D3E0";
static const std::string LINE_C = "3000E28011606000020786EE223B5F5B";
static const std::string A = "E280691500004028EF335E5C";
static const std::string B = "E28011606000020786EDD9E6";
static const std::string C = "E28011606000020786EE223B";

/** Answers like the module, as far as that is documented. */
struct Module {
  bool answers = true;
  bool knows_region = true;
  bool takes_region = true;
  bool takes_power = true;
  bool ends_rounds = true;
  int region = 1;  // USA, as delivered
  int power = 27;
  /** Whether it keeps what it was set to when it is switched off. */
  bool remembers = true;
  bool is_on = false;
  /** For how long it still starts. */
  int starting_ms = 0;
  uint32_t on_ms = 0;
  std::set<std::string> field;
  std::vector<std::string> commands;
  std::string out;

  void enable(bool on) {
    if (on && !is_on) {
      starting_ms = 500;
      if (!remembers) region = 1, power = 27;
    }
    is_on = on;
    if (!on) out.clear();
  }

  int count(const std::string &command) const {
    int n = 0;
    for (const auto &one : commands) n += one == command;
    return n;
  }
  void answer(const std::string &text) { out += "\n" + text + "\r\n"; }
  static std::string hex(int value) {
    char text[8];
    std::snprintf(text, sizeof(text), "%02X", value);
    return text;
  }
  void take(const std::string &frame) {
    if (frame.size() < 3 || frame.front() != '\n' || frame.back() != '\r') {
      std::printf("bad frame\n");
      failures++;
      return;
    }
    const std::string command = frame.substr(1, frame.size() - 2);
    commands.push_back(command);
    if (!is_on) {
      std::printf("%s to a module that is off\n", command.c_str());
      failures++;
    }
    if (!answers || !is_on || starting_ms > 0) return;
    if (command == "N4,00") {
      answer(knows_region ? "N" + hex(region) : "X");
    } else if (command.rfind("N5,", 0) == 0) {
      if (takes_region) region = std::strtol(command.c_str() + 3, nullptr, 16);
      answer("N" + hex(region));
    } else if (command == "N0,00") {
      answer("N" + hex(power));
    } else if (command.rfind("N1,", 0) == 0) {
      if (takes_power) power = std::strtol(command.c_str() + 3, nullptr, 16);  // no answer, says the maker
    } else if (command == "U") {
      if (region != 5) {
        std::printf("sent outside of the European band\n");
        failures++;
      }
      for (const auto &line : field) answer("U" + line);
      if (ends_rounds || field.empty()) answer("U");
    } else {
      answer("X");
    }
  }
};

static const uint32_t MINUTE = 60000;

struct World {
  Module module;
  Settings settings;
  Basket basket{settings};
  uint32_t now;
  int restarts = 0;
  struct Report : State {
    Reason reason;
  };
  std::vector<Report> reports;
  std::vector<Light> lights;

  explicit World(uint32_t start = 1000) : now(start) {
    basket.reader.write = [this](const std::string &frame) { module.take(frame); };
    basket.reader.enable = [this](bool on) {
      restarts += on;
      module.enable(on);
    };
    basket.on_report = [this](Reason reason) { reports.push_back({basket.state(), reason}); };
    basket.on_light = [this](Light light) { lights.push_back(light); };
    basket.begin(now);
  }
  void step() {
    std::string bytes;
    bytes.swap(module.out);
    for (char byte : bytes) basket.reader.feed(byte, now);
    basket.loop(now);
    now += 10;
    module.on_ms += module.is_on ? 10 : 0;
    module.starting_ms -= module.is_on ? 10 : 0;
  }
  void run(uint32_t ms) {
    for (uint32_t end = now + ms; int32_t(end - now) > 0;) step();
  }
  void learn(uint32_t seconds = 60) { basket.learn(now, seconds); }
  /** Long after the start, with nothing in the basket and nothing left to do. */
  void settle() {
    run(11 * MINUTE);
    reports.clear();
    lights.clear();
    module.commands.clear();
  }
  std::vector<Report> of(Reason reason) const {
    std::vector<Report> found;
    for (const auto &report : reports)
      if (report.reason == reason) found.push_back(report);
    return found;
  }
  std::set<std::string> inside() const {
    std::set<std::string> found;
    for (const auto &tag : basket.state().tags) found.insert(tag.epc);
    return found;
  }
};

using Tags = std::set<std::string>;
template<typename T> static Tags set_of(const std::vector<T> &list) {
  Tags found;
  for (const auto &one : list) found.insert(one.epc);
  return found;
}

/** The line of a made-up tag. */
static std::string line_for(int n) {
  char text[40];
  std::snprintf(text, sizeof(text), "3000E2801160600002078600%04X", n);
  std::string line = text;
  uint16_t crc = 0xFFFF;
  for (size_t i = 0; i < line.size(); i += 2) {
    crc ^= uint16_t((digit_of(line[i]) * 16 + digit_of(line[i + 1])) << 8);
    for (int bit = 0; bit < 8; bit++) crc = uint16_t(crc & 0x8000 ? (crc << 1) ^ 0x1021 : crc << 1);
  }
  std::snprintf(text, sizeof(text), "%04X", uint16_t(~crc));
  return line + text;
}

// ---- lines of the module

static void reads_an_epc() {
  CHECK(epc_of(LINE_A) == A);
  // 128 bits, as the M730 can have
  CHECK(epc_of("") == "");
}

static void refuses_broken_lines() {
  std::string wrong = LINE_A;
  wrong[10] = wrong[10] == '0' ? '1' : '0';
  CHECK(epc_of(wrong) == "");
  CHECK(epc_of(LINE_A.substr(0, 28)) == "");
  CHECK(epc_of(LINE_A.substr(1)) == "");
  CHECK(epc_of(LINE_A + "00") == "");
  CHECK(epc_of("3000") == "");
  CHECK(epc_of("30zz" + LINE_A.substr(4)) == "");
  CHECK(epc_of(std::string(400, '0')) == "");
}

static void a_line_without_end_does_not_fill_the_memory() {
  World world;
  world.settle();
  for (int i = 0; i < 100000; i++) world.basket.reader.feed('A', world.now);
  CHECK(world.basket.reader.buffered() <= 300);
  world.module.field = {LINE_A};
  world.run(4 * MINUTE);
  CHECK(world.inside() == Tags{A});
}

// ---- settings of the module

static void sets_region_and_power_before_it_sends() {
  World world;
  world.run(3000);
  CHECK(world.module.region == 5);
  CHECK(world.module.power == world.settings.power_dbm + 2);
  CHECK(world.module.count("N5,05") == 1);
  CHECK(world.module.count("U") > 0);
  CHECK(world.basket.reader.trouble() == Trouble::NONE);
}

static void writes_settings_only_when_they_differ() {
  World world;
  world.run(10 * 60 * 1000);
  CHECK(world.module.count("N5,05") == 1);
  CHECK(world.module.count("N1,14") == 1);
  CHECK(world.module.count("N4,00") > 30);  // but looks each time
}

static void does_not_send_without_the_european_band() {
  World world;
  world.module.takes_region = false;
  world.run(60 * 60 * 1000);
  CHECK(world.module.count("U") == 0);
  CHECK(world.basket.reader.trouble() == Trouble::REGION);
  // It may be kept in a memory that wears out.
  CHECK(world.module.count("N5,05") < 40);
}

static void does_not_send_if_the_region_is_unknown() {
  World world;
  world.module.knows_region = false;
  world.run(60000);
  CHECK(world.module.count("U") == 0);
  CHECK(world.basket.reader.trouble() == Trouble::REGION);
}

static void notices_a_module_that_has_forgotten_the_region() {
  World world;
  world.settle();
  world.module.region = 1;
  world.run(60000);  // the module itself complains above if it has to send
  CHECK(world.module.region == 5);
}

static void takes_another_power_at_once() {
  World world;
  world.settle();
  world.settings.power_dbm = 25;
  world.run(20000);
  CHECK(world.module.power == 27);
}

static void sends_no_more_than_the_maker_allows() {
  World world;
  world.settle();
  world.module.power = 10;
  world.settings.power_dbm = 40;
  world.run(20000);
  CHECK(world.module.power == 27);
}

static void a_power_the_module_does_not_take_is_tried_once() {
  World world;
  world.module.takes_power = false;
  world.module.field = {LINE_A};
  world.run(10 * 60 * 1000);
  CHECK(world.module.count("N1,14") == 1);
  CHECK(world.inside() == Tags{A});
}

static void a_module_that_forgets_is_set_again_each_time() {
  World world;
  world.module.remembers = false;
  world.settle();
  world.run(5 * MINUTE);  // the module itself complains above if it has to send elsewhere
  CHECK(world.module.count("N5,05") >= 18);
  CHECK(world.module.count("N1,14") == world.module.count("N5,05"));
  CHECK(world.basket.reader.trouble() == Trouble::NONE);
}

static void is_off_between_two_looks() {
  World world;
  world.settle();
  world.module.on_ms = 0;
  world.restarts = 0;
  world.run(60 * MINUTE);
  std::printf("idle hour: on for %u s, switched on %d times\n", world.module.on_ms / 1000, world.restarts);
  CHECK(world.restarts >= 235 && world.restarts <= 241);
  CHECK(world.module.on_ms < 60 * MINUTE / 8);
  CHECK(!world.module.is_on || world.module.starting_ms > 0 || !world.module.commands.empty());
  // The same with a garment that lies there.
  world.module.field = {LINE_A};
  world.run(10 * MINUTE);
  world.module.on_ms = 0;
  world.run(60 * MINUTE);
  std::printf("hour with a garment in it: on for %u s\n", world.module.on_ms / 1000);
  CHECK(world.module.on_ms < 60 * MINUTE / 6);
}

static void stays_on_if_it_must_not_be_switched_off() {
  World world;
  world.settings.sleeps = false;
  world.settle();
  world.restarts = 0;
  world.module.on_ms = 0;
  world.run(10 * MINUTE);
  CHECK(world.restarts == 0);
  CHECK(world.module.on_ms == 10 * MINUTE);
}

// ---- the basket

static void looks_every_15_seconds() {
  World world;
  world.settle();
  world.run(150000);
  const int looks = world.module.count("N4,00");
  CHECK(looks >= 9 && looks <= 11);
  CHECK(world.module.count("U") <= looks * int(world.settings.look_rounds));
}

static void counts_a_tag_that_stays() {
  World world;
  world.settle();
  world.module.field = {LINE_A};
  world.run(2 * MINUTE + 50000);
  CHECK(world.of(Reason::ARRIVAL).empty());
  CHECK(world.inside().empty());
  CHECK(world.basket.state().seen == std::vector<std::string>{A});
  world.run(MINUTE);
  const auto arrivals = world.of(Reason::ARRIVAL);
  CHECK(arrivals.size() == 1);
  if (arrivals.empty()) return;
  CHECK(set_of(arrivals[0].tags) == Tags{A});
  CHECK(arrivals[0].seen.empty());
  CHECK(arrivals[0].tags[0].is_sure);
  CHECK(arrivals[0].is_complete);
  // It carries the time it began, which stays the same.
  CHECK(arrivals[0].tags[0].age_s >= 180 && arrivals[0].tags[0].age_s < 240);
  const uint32_t age = world.basket.state().tags[0].age_s;
  world.run(60 * MINUTE);
  CHECK(world.basket.state().tags[0].age_s - age == 3600);
  // And it is said only once.
  CHECK(world.of(Reason::ARRIVAL).size() == 1);
}

static void whoever_stands_beside_the_basket_does_not_count() {
  for (uint32_t ms : {4000, 20000, 90000, 170000}) {
    for (uint32_t moment = 0; moment < 15000; moment += 2500) {
      World world;
      world.settle();
      world.run(moment);
      world.module.field = {LINE_A};
      world.run(ms);
      world.module.field.clear();
      world.run(12 * MINUTE);
      CHECK(world.of(Reason::ARRIVAL).empty());
    }
  }
  // Also not somebody who comes by again and again.
  World world;
  world.settle();
  for (int n = 0; n < 30; n++) {
    world.module.field = {LINE_A};
    world.run(20000);
    world.module.field.clear();
    world.run(MINUTE);
  }
  CHECK(world.of(Reason::ARRIVAL).empty());
}

static void counts_a_tag_that_is_hard_to_read() {
  // Seen in two of three looks.
  World world;
  world.settle();
  for (int n = 0; n < 60; n++) {
    world.module.field.clear();
    if (n % 3) world.module.field = {LINE_A};
    world.run(15000);
  }
  CHECK(world.inside() == Tags{A});
  CHECK(world.of(Reason::ARRIVAL).size() == 1);
}

static void a_tag_at_the_edge_does_not_come_again_and_again() {
  // Seen every eighth minute it was never away.
  World world;
  world.settle();
  world.module.field = {LINE_A};
  world.run(5 * MINUTE);
  const uint32_t age = world.basket.state().tags.at(0).age_s;
  for (int n = 0; n < 10; n++) {
    world.module.field.clear();
    world.run(8 * MINUTE);
    world.module.field = {LINE_A};
    world.run(MINUTE);
  }
  CHECK(world.of(Reason::ARRIVAL).size() == 1);
  CHECK(world.basket.state().tags.at(0).age_s - age == 90 * 60);
}

static void reads_30_seconds_after_a_new_tag_and_then_rests() {
  World world;
  world.settle();
  world.module.field = {LINE_A};
  world.run(17000);
  world.module.commands.clear();
  world.run(10000);
  const int reading = world.module.count("U");
  CHECK(reading > 30);
  world.run(30000);
  world.module.commands.clear();
  world.run(10000);
  CHECK(world.module.count("U") <= int(world.settings.look_rounds));
}

static void forgets_a_tag_that_is_gone() {
  World world;
  world.settle();
  world.module.field = {LINE_A, LINE_B};
  world.run(4 * MINUTE);
  CHECK(world.inside() == (Tags{A, B}));
  world.module.field = {LINE_B};
  world.run(world.settings.gone_ms - MINUTE);
  CHECK(world.inside() == (Tags{A, B}));
  world.reports.clear();
  world.run(2 * MINUTE);
  CHECK(world.inside() == Tags{B});
  const auto states = world.of(Reason::STATE);
  CHECK(!states.empty() && set_of(states.back().tags) == Tags{B});
  // Back again it is new.
  world.module.field = {LINE_A, LINE_B};
  world.run(4 * MINUTE);
  const auto arrivals = world.of(Reason::ARRIVAL);
  CHECK(arrivals.size() == 1);
  if (arrivals.empty()) return;
  for (const auto &tag : arrivals[0].tags) CHECK((tag.age_s < 300) == (tag.epc == A));
}

static void remembers_what_came_and_left_while_nobody_listened() {
  World world;
  world.settle();
  world.module.field = {LINE_A};
  world.run(20 * MINUTE);
  CHECK(world.basket.state().left.empty());
  world.module.field.clear();
  world.run(60 * MINUTE);
  const auto left = world.basket.state().left;
  CHECK(left.size() == 1);
  if (left.empty()) return;
  CHECK(left[0].epc == A && left[0].is_sure);
  // Since when it was there and until when, not until when that was noticed.
  CHECK(left[0].age_s >= 79 * 60 && left[0].age_s <= 80 * 60);
  CHECK(left[0].gone_s >= 60 * 60 - 1 && left[0].gone_s <= 61 * 60);
  // It comes and leaves again: both are kept.
  world.module.field = {LINE_A};
  world.run(10 * MINUTE);
  world.module.field.clear();
  world.run(11 * MINUTE);
  CHECK(world.basket.state().left.size() == 2);
  // Whoever only came by did not lie there.
  world.module.field = {LINE_B};
  world.run(MINUTE);
  world.module.field.clear();
  world.run(11 * MINUTE);
  CHECK(world.basket.state().left.size() == 2);
}

static void does_not_remember_without_an_end() {
  World world;
  world.settle();
  for (int part = 0; part < 2; part++) {
    for (int n = 0; n < 40; n++) world.module.field.insert(line_for(part * 40 + n));
    world.run(5 * MINUTE);
    world.module.field.clear();
    world.run(11 * MINUTE);
  }
  const auto left = world.basket.state().left;
  CHECK(left.size() == 50);
  // The latest are the ones that count.
  int late = 0;
  for (const auto &one : left) late += one.age_s < 17 * 60;
  CHECK(late == 40);
  world.settings.remember_ms = 60 * MINUTE;
  world.run(65 * MINUTE);
  CHECK(world.basket.state().left.empty());
}

static void more_tags_than_it_can_keep_are_not_a_complete_list() {
  World world;
  world.settle();
  for (int n = 0; n < 120; n++) world.module.field.insert(line_for(n));
  world.run(5 * MINUTE);
  CHECK(world.inside().size() == 100);
  CHECK(!world.basket.state().is_complete);
  // Those that only came by leave their places to others.
  World other;
  other.settle();
  for (int n = 0; n < 100; n++) other.module.field.insert(line_for(n));
  other.run(20000);
  other.module.field = {LINE_A};
  other.run(5 * MINUTE);
  CHECK(other.inside() == Tags{A});
  other.run(20 * MINUTE);
  CHECK(other.basket.state().is_complete);
}

static void reports_from_time_to_time() {
  World world;
  world.settle();
  world.run(30 * 60 * 1000);
  const auto states = world.of(Reason::STATE);
  CHECK(states.size() >= 5 && states.size() <= 7);
  for (const auto &report : states) CHECK(report.is_complete && report.tags.empty());
}

static void a_module_that_sends_one_tag_and_no_end() {
  World world;
  world.module.ends_rounds = false;
  world.module.field = {LINE_A};
  world.run(5 * MINUTE);
  CHECK(world.inside() == Tags{A});
  CHECK(world.basket.reader.trouble() == Trouble::NONE);
}

static void after_a_start_nobody_knows_what_is_new() {
  World world;
  world.module.field = {LINE_A};
  world.run(9 * MINUTE);
  CHECK(world.of(Reason::ARRIVAL).size() == 1);
  for (const auto &report : world.reports) CHECK(!report.is_complete);
  CHECK(!world.basket.state().tags.at(0).is_sure);
  world.run(3 * MINUTE);
  CHECK(world.reports.back().is_complete);
  world.module.field = {LINE_A, LINE_B};
  world.run(4 * MINUTE);
  for (const auto &tag : world.basket.state().tags) CHECK(tag.is_sure == (tag.epc == B));
}

// ---- learning

static void learns_a_tag_quickly() {
  World world;
  world.settle();
  world.learn();
  CHECK(world.lights.back() == Light::WAITING);
  world.run(5000);
  world.module.field = {LINE_A};
  world.run(4500);
  const auto learned = world.of(Reason::NEAR);
  CHECK(learned.size() == 1);
  if (!learned.empty()) CHECK(set_of(learned[0].near) == Tags{A});
}

static void two_at_once_come_in_one_report() {
  World world;
  world.settle();
  world.learn();
  world.module.field = {LINE_A};
  world.run(1200);
  world.module.field = {LINE_A, LINE_B};
  world.run(8000);
  const auto learned = world.of(Reason::NEAR);
  CHECK(learned.size() == 1);
  if (!learned.empty()) CHECK(set_of(learned[0].near) == (Tags{A, B}));
  // One of them is taken away: now it can be only the other.
  world.basket.signal(world.now, "several", 50);
  CHECK(world.lights.back() == Light::SEVERAL);
  world.module.field = {LINE_B};
  world.run(8000);
  CHECK(set_of(world.of(Reason::NEAR).back().near) == Tags{B});
}

static void says_since_when_something_is_held_to_it() {
  World world;
  world.settle();
  world.module.field = {LINE_A};
  world.run(20 * MINUTE);
  world.reports.clear();
  // It has been there all the time, also if it is not seen now and then.
  world.basket.signal(world.now, "waiting", 60);
  world.module.field.clear();
  world.run(2000);
  world.module.field = {LINE_A};
  world.run(9000);
  CHECK(world.of(Reason::NEAR).size() == 1);
  CHECK(world.of(Reason::NEAR).at(0).near.at(0).age_s > 1100);
  // Taken away for a moment it is new, although it never left the basket.
  world.module.field.clear();
  world.run(12000);
  world.module.field = {LINE_A};
  world.run(6000);
  CHECK(world.of(Reason::NEAR).back().near.at(0).age_s <= 6);
  CHECK(world.basket.state().tags.at(0).age_s > 1100);
}

static void something_new_is_told_without_learning_and_once() {
  // The app may be waiting for it.
  World world;
  world.settle();
  world.module.field = {LINE_A};
  world.run(22000);
  const auto near = world.of(Reason::NEAR);
  CHECK(near.size() == 1);
  if (!near.empty()) CHECK(set_of(near[0].near) == Tags{A} && !near[0].is_learning);
  world.run(20 * MINUTE);
  CHECK(world.of(Reason::NEAR).size() == 1);
  CHECK(world.basket.state().near.empty());
}

static void something_that_comes_back_is_told_again() {
  // Taken out of the basket and held to the reader later, for a garment in the app.
  World world;
  world.settle();
  world.module.field = {LINE_A};
  world.run(20 * MINUTE);
  world.module.field.clear();
  world.run(4 * MINUTE);
  world.reports.clear();
  world.module.field = {LINE_A};
  world.run(35000);
  const auto near = world.of(Reason::NEAR);
  CHECK(near.size() == 1);
  if (!near.empty()) CHECK(near[0].near.at(0).age_s < 20);
  // It has not left the basket for that.
  world.run(5 * MINUTE);
  CHECK(world.of(Reason::ARRIVAL).empty());
}

static void a_flickering_pile_does_not_chatter() {
  World world;
  world.settle();
  std::srand(1);
  world.learn();
  for (int step = 0; step < 7200; step++) {
    if (step % 100 == 0) world.learn();
    world.module.field.clear();
    for (int n = 0; n < 30; n++)
      if (std::rand() % 100 < 35) world.module.field.insert(line_for(n));
    world.run(500);
  }
  std::printf("an hour of learning beside a pile: %zu reports\n", world.reports.size());
  CHECK(world.reports.size() <= 900);
}

static void an_answer_does_not_bring_about_the_next_report() {
  World world;
  world.settle();
  world.module.field = {LINE_A, LINE_B};
  world.learn();
  size_t answered = 0;
  for (uint32_t ms = 0; ms < 30000; ms += 10) {
    world.step();
    for (; answered < world.reports.size(); answered++) world.basket.signal(world.now, "several", 50);
  }
  CHECK(world.of(Reason::NEAR).size() <= 5);
}

static void two_at_once_without_learning_come_in_one_report() {
  World world;
  world.settle();
  world.module.field = {LINE_A, LINE_B};
  world.run(30000);
  const auto near = world.of(Reason::NEAR);
  CHECK(near.size() == 1);
  if (!near.empty()) CHECK(set_of(near[0].near) == (Tags{A, B}));
  world.run(4 * MINUTE);
  CHECK(world.of(Reason::ARRIVAL).size() == 1);
}

static void one_garment_after_the_other() {
  World world;
  world.settle();
  world.learn();
  for (const auto &line : {LINE_A, LINE_B, LINE_C}) {
    world.module.field = {line};
    world.run(8000);
    world.basket.signal(world.now, "connected", 0);
    CHECK(world.lights.back() == Light::CONNECTED);
    world.module.field.clear();
    world.run(40000);  // together longer than the minute
    CHECK(world.lights.back() == Light::WAITING);
  }
  Tags told;
  for (const auto &report : world.of(Reason::NEAR))
    for (const auto &tag : report.near) told.insert(tag.epc);
  CHECK(told == (Tags{A, B, C}));
}

static void what_is_still_held_to_it_is_told_again_until_it_is_connected() {
  // Somebody holds the garment first and taps in the app afterwards.
  World world;
  world.settle();
  world.learn();
  world.module.field = {LINE_A};
  world.run(25000);
  const auto told = world.of(Reason::NEAR).size();
  CHECK(told >= 3 && told <= 4);
  world.basket.signal(world.now, "connected", 0);
  world.run(50000);
  CHECK(world.of(Reason::NEAR).size() == told);
}

static void learning_ends_by_itself() {
  World world;
  world.settle();
  world.learn();
  world.run(61000);
  CHECK(world.lights.back() == Light::OFF);
  world.module.commands.clear();
  world.run(15000);
  CHECK(world.module.count("U") <= 2 * int(world.settings.look_rounds));
}

static void a_strange_signal_does_nothing() {
  World world;
  world.settle();
  world.basket.signal(world.now, "", 60);
  world.basket.signal(world.now, "wear", 60);
  world.basket.signal(world.now, "waiting", -5);
  CHECK(world.lights.empty());
  world.basket.signal(world.now, "waiting", 1000000);
  world.run(125000);
  CHECK(world.lights.back() == Light::OFF);
}

// ---- when something is wrong

static void a_silent_module_is_told_and_started_again() {
  World world;
  world.settle();
  world.module.field = {LINE_A};
  world.run(4 * MINUTE);
  world.reports.clear();
  const int before = world.restarts;
  world.module.answers = false;
  world.run(60000);
  CHECK(world.basket.reader.trouble() == Trouble::SILENT);
  CHECK(world.restarts > before);
  CHECK(!world.reports.empty() && world.reports.back().trouble == Trouble::SILENT);
  CHECK(!world.reports.back().is_complete);
  // For an hour nobody knows what is in the basket, so nothing has left it.
  world.run(60 * 60 * 1000);
  CHECK(world.inside() == Tags{A});
  CHECK(world.restarts - before < 25);
  world.module.answers = true;
  world.run(17 * MINUTE);
  CHECK(world.basket.reader.trouble() == Trouble::NONE);
  CHECK(world.reports.back().trouble == Trouble::NONE);
  CHECK(world.reports.back().is_complete);
  CHECK(world.of(Reason::ARRIVAL).empty());
}

static void noise_is_no_answer() {
  World world;
  world.settle();
  world.module.answers = false;
  for (int n = 0; n < 60000; n += 10) {
    world.basket.reader.feed(uint8_t(n * 7), world.now);
    world.basket.reader.feed(n % 50 ? 'U' : '\n', world.now);
    world.step();
  }
  CHECK(world.basket.reader.trouble() == Trouble::SILENT);
  CHECK(world.inside().empty());
}

static void the_clock_may_begin_again() {
  // After 49 days the milliseconds start at 0.
  World world(uint32_t(0) - 13 * MINUTE);
  world.settle();
  world.module.field = {LINE_A};
  world.run(4 * MINUTE);
  CHECK(world.inside() == Tags{A});
  CHECK(world.basket.state().tags.at(0).age_s < 240);
  world.module.field.clear();
  world.run(world.settings.gone_ms + 60000);
  CHECK(world.inside().empty());
}

#define RUN(test) (current = #test, test(), count++)
int main() {
  int count = 0;
  RUN(reads_an_epc);
  RUN(refuses_broken_lines);
  RUN(a_line_without_end_does_not_fill_the_memory);
  RUN(sets_region_and_power_before_it_sends);
  RUN(writes_settings_only_when_they_differ);
  RUN(does_not_send_without_the_european_band);
  RUN(does_not_send_if_the_region_is_unknown);
  RUN(notices_a_module_that_has_forgotten_the_region);
  RUN(takes_another_power_at_once);
  RUN(sends_no_more_than_the_maker_allows);
  RUN(a_power_the_module_does_not_take_is_tried_once);
  RUN(a_module_that_forgets_is_set_again_each_time);
  RUN(is_off_between_two_looks);
  RUN(stays_on_if_it_must_not_be_switched_off);
  RUN(looks_every_15_seconds);
  RUN(counts_a_tag_that_stays);
  RUN(whoever_stands_beside_the_basket_does_not_count);
  RUN(counts_a_tag_that_is_hard_to_read);
  RUN(a_tag_at_the_edge_does_not_come_again_and_again);
  RUN(reads_30_seconds_after_a_new_tag_and_then_rests);
  RUN(forgets_a_tag_that_is_gone);
  RUN(remembers_what_came_and_left_while_nobody_listened);
  RUN(does_not_remember_without_an_end);
  RUN(more_tags_than_it_can_keep_are_not_a_complete_list);
  RUN(reports_from_time_to_time);
  RUN(a_module_that_sends_one_tag_and_no_end);
  RUN(after_a_start_nobody_knows_what_is_new);
  RUN(learns_a_tag_quickly);
  RUN(two_at_once_come_in_one_report);
  RUN(says_since_when_something_is_held_to_it);
  RUN(something_new_is_told_without_learning_and_once);
  RUN(something_that_comes_back_is_told_again);
  RUN(a_flickering_pile_does_not_chatter);
  RUN(an_answer_does_not_bring_about_the_next_report);
  RUN(two_at_once_without_learning_come_in_one_report);
  RUN(one_garment_after_the_other);
  RUN(what_is_still_held_to_it_is_told_again_until_it_is_connected);
  RUN(learning_ends_by_itself);
  RUN(a_strange_signal_does_nothing);
  RUN(a_silent_module_is_told_and_started_again);
  RUN(noise_is_no_answer);
  RUN(the_clock_may_begin_again);
  std::printf("%d tests, %d failures\n", count, failures);
  return failures ? 1 : 0;
}
