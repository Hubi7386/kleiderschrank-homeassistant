#pragma once

#include <cstdint>
#include <string>

namespace esphome::korbleser {

/**
 * Everything that is not certain about the module, in one place. None of it has been tried on an FM-507 yet.
 *
 * [maker]    in the maker's list of commands for the FM-503, whose family the FM-507 belongs to
 * [reported] by people who use such modules (FM-503, 504, 507, 509), on the web
 * [assumed]  a guess that has to be checked with the module
 *
 * What is most likely to need a change can be changed in Home Assistant while it runs, see ../../waeschekorb.yaml.
 */
struct Settings {
  // The line itself, set in waeschekorb.yaml: 38400 baud, 8N1 [maker, reported]; 3.3 V on RX and TX [assumed].
  // A command is LF, text, CR; an answer is LF, text, CR LF [maker, reported].

  /** Reads several tags, `Q` reads one [maker, reported]. */
  std::string read_command = "U";
  /** 05 is 865 to 868 MHz, with `N5` to set and `N4` to ask [maker, reported]. */
  int region = 0x05;
  /** -2 to 25, sent with 2 added as two hexadecimal digits: `N1` to set and `N0` to ask [maker, reported]. */
  int power_dbm = 18;

  /** A round of `U` ends with an empty `U` [reported]. If it does not, it ends when nothing has come for so long [assumed]. */
  uint32_t quiet_ms = 150;
  /** So long an answer may take [assumed]. */
  uint32_t answer_ms = 500;
  /** From power on, or from EN going high, until it answers [assumed]. */
  uint32_t boot_ms = 800;
  /** After a change of region or power [reported]. */
  uint32_t settle_ms = 330;
  /** Between two rounds [assumed]: long enough for it not to get hot. */
  uint32_t pause_ms = 100;
  /** Switches it off with EN while there is nothing to read. That EN does so is in the shop's description [assumed]. */
  bool sleeps = true;

  // From here on it is about the basket, not about the module. Whether it suits a full, wet basket is [assumed].

  /** From one look to the next. */
  uint32_t look_every_ms = 15000;
  /** Rounds of one look. */
  uint32_t look_rounds = 3;
  /** How long it reads after a new tag, to be quick when somebody wants to connect it. */
  uint32_t read_ms = 30000;
  /** Over so long a time a tag must have been seen to count as put into the basket. */
  uint32_t stay_ms = 3 * 60 * 1000;
  /** In so many percent of the looks within that time. */
  int stay_percent = 60;
  /** Not seen for so long, it has left the basket. */
  uint32_t gone_ms = 10 * 60 * 1000;
  /** What has left is told for so long, if nobody could be told before. The app does nothing with older ones. */
  uint32_t remember_ms = 7 * 24 * 60 * 60 * 1000;
  /** Not seen in so many rounds, it was taken away from the reader for a moment. */
  uint32_t away_rounds = 24;
  /** What was seen within this time is held to the reader now. */
  uint32_t near_ms = 3000;
  /** So long nothing must have changed before that is told, so that two tags come together. */
  uint32_t steady_ms = 1500;
  /** But not longer than this. */
  uint32_t patience_ms = 6000;
  /** Between two reports of what is held to it. */
  uint32_t gap_ms = 4000;
  /** What is still held to it while it learns is told again after this, for an app that asks only now. */
  uint32_t again_ms = 8000;
  uint32_t learn_s = 60;
  uint32_t report_every_ms = 5 * 60 * 1000;
};

/** Whether `now` has reached `at`, also when the clock has begun again at 0 in between. */
inline bool reached(uint32_t now, uint32_t at) { return int32_t(now - at) >= 0; }

}  // namespace esphome::korbleser
