#pragma once

#include <cstdio>
#include <functional>
#include <string>

#include "settings.h"

namespace esphome::korbleser {

/** SILENT: no answer. REGION: not known to be set to Europe, so it does not send. COMMAND: it does not know how to read. */
enum class Trouble { NONE, SILENT, REGION, COMMAND };

inline int digit_of(char c) {
  if (c >= '0' && c <= '9') return c - '0';
  if (c >= 'A' && c <= 'F') return c - 'A' + 10;
  return -1;
}

/**
 * The EPC in what the module says about a tag: PC, EPC and CRC, as hexadecimal digits [maker]. Empty if something got
 * lost or changed on the way: the length is in the PC, and the CRC over everything leaves a fixed rest (ISO 18000-63;
 * holds for the readings posted in forums).
 */
inline std::string epc_of(const std::string &line) {
  // 31 words is what the PC can say.
  if (line.size() < 12 || line.size() > 8 + 31 * 4 || line.size() % 4 != 0) return "";
  uint16_t crc = 0xFFFF;
  int pc = 0;
  for (size_t i = 0; i < line.size(); i += 2) {
    const int high = digit_of(line[i]), low = digit_of(line[i + 1]);
    if (high < 0 || low < 0) return "";
    const int byte = high * 16 + low;
    if (i < 4) pc = pc * 256 + byte;
    crc ^= uint16_t(byte << 8);
    for (int bit = 0; bit < 8; bit++) crc = uint16_t(crc & 0x8000 ? (crc << 1) ^ 0x1021 : crc << 1);
  }
  const size_t words = pc >> 11;
  if (crc != 0x1D0F || line.size() != 8 + words * 4) return "";
  return line.substr(4, words * 4);
}

/**
 * Talks to the module: sets it up, asks for tags as long as that is wanted, switches it off when it is not, and
 * starts it again if it is silent.
 * It never asks for tags without having heard, at most 10 seconds ago, that it is set to Europe.
 */
class Reader {
 public:
  explicit Reader(const Settings &settings) : settings_(settings) {}

  std::function<void(const std::string &)> write;
  /** The line EN: off switches the module off. */
  std::function<void(bool)> enable;
  std::function<void(const std::string &epc)> on_tag;
  /** One round of reading is over. */
  std::function<void()> on_round;
  /** Each whole line, for the log. */
  std::function<void(const std::string &)> on_line;

  Trouble trouble() const { return trouble_; }
  size_t buffered() const { return line_.size(); }

  void begin(uint32_t now) {
    start(now);
  }

  /** Whether it is to read. */
  void want(bool wanted) { wanted_ = wanted; }

  void feed(uint8_t byte, uint32_t now) {
    if (byte == '\n' || byte == '\r') {
      if (!line_.empty() && !is_too_long_) {
        if (on_line) on_line(line_);
        take(line_, now);
      }
      line_.clear();
      is_too_long_ = false;
      return;
    }
    if (line_.size() >= 200) is_too_long_ = true;
    else line_ += char(byte);
  }

  void loop(uint32_t now) {
    const bool is_due = reached(now, until_);
    switch (step_) {
      case Step::BOOT:
      case Step::WAIT:
        if (is_due) ask(Step::ASK_REGION, now);
        break;
      case Step::OFF:
        if (is_due) start(now);
        break;
      case Step::ASLEEP:
        if (wanted_) start(now);
        break;
      case Step::REST:
        if (!wanted_ && settings_.sleeps) {
          if (enable) enable(false);
          step_ = Step::ASLEEP;
          break;
        }
        if (!wanted_ || !is_due) break;
        ask(reached(now, checked_ + RECHECK_MS) ? Step::ASK_REGION : Step::READ, now);
        break;
      case Step::SETTLE_REGION:
        if (is_due) ask(Step::ASK_REGION, now);
        break;
      case Step::SETTLE_POWER:
        if (is_due) ask(Step::ASK_POWER, now);
        break;
      case Step::ASK_REGION:
      case Step::ASK_POWER:
        if (is_due) miss(now);
        break;
      case Step::READ:
        if (!is_due) break;
        if (has_answered_) end_round(now);
        else miss(now);
        break;
    }
  }

 private:
  enum class Step { OFF, ASLEEP, BOOT, WAIT, ASK_REGION, SETTLE_REGION, ASK_POWER, SETTLE_POWER, REST, READ };

  static constexpr uint32_t RECHECK_MS = 10000;
  static constexpr uint32_t FIRST_PAUSE_MS = 10000;
  static constexpr uint32_t LONGEST_PAUSE_MS = 5 * 60 * 1000;
  static constexpr int MISSES = 3;

  void start(uint32_t now) {
    if (enable) enable(true);
    // It may have forgotten what it was set to, which is then written once more.
    power_written_ = -1;
    go(Step::BOOT, now, settings_.boot_ms);
  }

  void go(Step step, uint32_t now, uint32_t ms) {
    step_ = step;
    until_ = now + ms;
  }

  void send(const std::string &command) {
    // What is left of an earlier answer is not one to this.
    line_.clear();
    is_too_long_ = false;
    if (write) write("\n" + command + "\r");
  }

  void send(const char *command, int value) {
    char text[16];
    std::snprintf(text, sizeof(text), "%s,%02X", command, unsigned(value) & 0xFF);
    send(std::string(text));
  }

  void ask(Step step, uint32_t now) {
    has_answered_ = false;
    go(step, now, settings_.answer_ms);
    if (step == Step::ASK_REGION) send("N4", 0);
    else if (step == Step::ASK_POWER) send("N0", 0);
    else send(settings_.read_command);
  }

  int wanted_power() const {
    const int dbm = settings_.power_dbm;
    return (dbm < -2 ? -2 : dbm > 25 ? 25 : dbm) + 2;
  }

  void end_round(uint32_t now) {
    go(Step::REST, now, settings_.pause_ms);
    if (on_round) on_round();
  }

  /** It has understood, so whatever was wrong is over. */
  void heard() {
    misses_ = 0;
    pause_ = FIRST_PAUSE_MS;
  }

  void miss(uint32_t now) {
    if (++misses_ < MISSES) {
      ask(Step::ASK_REGION, now);
      return;
    }
    trouble_ = Trouble::SILENT;
    misses_ = 0;
    // Its settings may be gone, or never have arrived.
    region_writes_ = 0;
    if (enable) enable(false);
    pause(Step::OFF, now);
  }

  void pause(Step step, uint32_t now) {
    go(step, now, pause_);
    pause_ = pause_ * 2 > LONGEST_PAUSE_MS ? LONGEST_PAUSE_MS : pause_ * 2;
  }

  void give_up(Trouble trouble, uint32_t now) {
    trouble_ = trouble;
    region_writes_ = 0;
    pause(Step::WAIT, now);
  }

  void take(const std::string &line, uint32_t now) {
    const char kind = line[0];
    const std::string rest = line.substr(1);
    if (step_ == Step::READ) {
      if (line == "X") {
        misses_ = 0;
        give_up(Trouble::COMMAND, now);
        return;
      }
      if (kind != settings_.read_command[0]) return;
      const std::string epc = epc_of(rest);
      // Anything else is a broken line.
      if (epc.empty() && !rest.empty()) return;
      has_answered_ = true;
      heard();
      trouble_ = Trouble::NONE;
      if (epc.empty()) {
        end_round(now);
        return;
      }
      until_ = now + settings_.quiet_ms;
      if (on_tag) on_tag(epc);
      return;
    }
    if (step_ != Step::ASK_REGION && step_ != Step::ASK_POWER) return;
    if (line == "X") {
      misses_ = 0;
      if (step_ == Step::ASK_REGION) give_up(Trouble::REGION, now);
      else ready(now);  // Then it sends with what it is set to, which the band allows.
      return;
    }
    if (kind != 'N' || rest.size() != 2 || digit_of(rest[0]) < 0 || digit_of(rest[1]) < 0) return;
    const int value = digit_of(rest[0]) * 16 + digit_of(rest[1]);
    if (step_ == Step::ASK_REGION) {
      if (value == settings_.region) {
        region_writes_ = 0;
        ask(Step::ASK_POWER, now);
      } else if (region_writes_++ < 2) {
        send("N5", settings_.region);
        go(Step::SETTLE_REGION, now, settings_.settle_ms);
      } else {
        misses_ = 0;
        give_up(Trouble::REGION, now);
      }
      return;
    }
    const int power = wanted_power();
    if (value == power) {
      power_refused_ = -1;
    } else if (power_written_ == power) {
      // Not tried again: it may be kept in a memory that wears out.
      power_refused_ = power;
    } else if (power_refused_ != power) {
      power_written_ = power;
      send("N1", power);
      go(Step::SETTLE_POWER, now, settings_.settle_ms);
      return;
    }
    ready(now);
  }

  void ready(uint32_t now) {
    checked_ = now;
    go(Step::REST, now, 0);
  }

  const Settings &settings_;
  Trouble trouble_ = Trouble::NONE;
  Step step_ = Step::OFF;
  uint32_t until_ = 0;
  uint32_t checked_ = 0;
  uint32_t pause_ = FIRST_PAUSE_MS;
  int misses_ = 0;
  int region_writes_ = 0;
  int power_written_ = -1;
  int power_refused_ = -1;
  bool wanted_ = false;
  bool has_answered_ = false;
  bool is_too_long_ = false;
  std::string line_;
};

}  // namespace esphome::korbleser
