#pragma once

#include <map>
#include <string>
#include <vector>

#include "reader.h"

namespace esphome::korbleser {

/**
 * ARRIVAL: a tag has come and stayed. NEAR: what is held to the reader has changed, or something new is there.
 * STATE: everything else.
 */
enum class Reason { ARRIVAL, NEAR, STATE };
enum class Light { OFF, WAITING, CONNECTED, SEVERAL, TROUBLE };

/** What is known of the basket at the moment. */
struct State {
  struct Lying {
    std::string epc;
    /** Since when it has been there, in seconds. The same stay always has the same beginning. */
    uint32_t age_s;
    /** Whether it was away before. Shortly after a start nobody knows. */
    bool is_sure;
  };
  struct Near {
    std::string epc;
    /** Since when it is held there, in seconds. Taken away for a moment, it begins anew. */
    uint32_t age_s;
  };
  struct Left {
    std::string epc;
    /** When it had come and when it was seen last, in seconds from now. */
    uint32_t age_s, gone_s;
    bool is_sure;
  };
  std::vector<Lying> tags;
  /** What had stayed and has left since, the oldest first. Nobody may have been there to hear of it. */
  std::vector<Left> left;
  /** Seen lately, but not long enough to count. */
  std::vector<std::string> seen;
  std::vector<Near> near;
  /** Whether what is neither in `tags` nor in `seen` is not in the basket. */
  bool is_complete;
  bool is_learning;
  Trouble trouble;
};

/** Decides from what the reader sees which tags lie in the basket. Whose they are it does not know. */
class Basket {
 public:
  explicit Basket(const Settings &settings) : reader(settings), settings_(settings) {}

  Reader reader;
  /** There is news; what it is says `state`. */
  std::function<void(Reason)> on_report;
  std::function<void(Light)> on_light;

  void begin(uint32_t now) {
    now_ = now;
    reader.on_tag = [this](const std::string &epc) { saw(epc); };
    reader.on_round = [this]() { rounds_++; };
    reader.begin(now);
    // After a start nobody knows what is in there.
    read(settings_.read_ms);
    reported_ = now;
  }

  State state() const {
    State state{{}, {}, {}, {}, is_complete(), is_learning_, reader.trouble()};
    for (const auto &[epc, tag] : tags_) {
      if (tag.counts) state.tags.push_back({epc, uint32_t((clock_ - tag.first) / 1000), tag.is_sure});
      else state.seen.push_back(epc);
    }
    for (const auto &one : left_)
      state.left.push_back(
          {one.epc, uint32_t((clock_ - one.first) / 1000), uint32_t((clock_ - one.last) / 1000), one.is_sure});
    if (now_ - told_at_ < NEAR_LASTS_MS)
      for (const auto &epc : told_near_)
        if (auto found = tags_.find(epc); found != tags_.end())
          state.near.push_back({epc, uint32_t((clock_ - found->second.came) / 1000)});
    return state;
  }

  /** Reads without a pause and tells what is held to it. */
  void learn(uint32_t now, uint32_t seconds) {
    now_ = now;
    is_settled_ = false;
    is_learning_ = true;
    learn_until_ = now + (seconds > MAX_LEARN_S ? MAX_LEARN_S : seconds) * 1000;
    told_near_.clear();
    near_.clear();
    near_changed_ = near_open_ = now;
    show(Light::WAITING);
  }

  /** What has become of the tag that was held to it, from Home Assistant. */
  void signal(uint32_t now, const std::string &state, int seconds) {
    if (state == "connected") {
      // The next garment may follow.
      if (is_learning_) {
        // What is held to it now is done with.
        const auto near = seen_now();
        learn(now, settings_.learn_s);
        near_ = told_near_ = near;
        is_settled_ = true;
      }
      flash(now, Light::CONNECTED);
    } else if (seconds > 0 && (state == "waiting" || state == "several")) {
      if (!is_learning_) learn(now, seconds);
      if (state == "several") flash(now, Light::SEVERAL);
    }
  }

  /** Tells the list again, for somebody who was not there. */
  void report_soon() { is_due_ = true; }

  void loop(uint32_t now) {
    const uint32_t passed = now - now_;
    now_ = now;
    clock_ += passed;
    reader.loop(now);
    follow_trouble(passed);
    if (is_learning_ && reached(now, learn_until_)) is_learning_ = false;
    choose_phase();
    reader.want(phase_ != Phase::REST || is_learning_);
    forget();
    if (is_complete() != was_complete_) {
      was_complete_ = is_complete();
      is_due_ = is_due_ || was_complete_;
    }
    tell();
    if (!is_flashing_ || reached(now, flash_until_)) {
      is_flashing_ = false;
      show(is_learning_ ? Light::WAITING : reader.trouble() == Trouble::NONE ? Light::OFF : Light::TROUBLE);
    }
  }

 private:
  enum class Phase { REST, LOOK, READ };
  struct Tag {
    /** By `clock_`: since when it is there, and since when it is held to the reader without a break. */
    uint64_t first, came;
    bool is_sure;
    uint32_t last;
    /** The round it was last seen in. */
    uint32_t round;
    /** Begin of the second that bit 0 stands for. */
    uint32_t second;
    /** In which of the last seconds it was seen. */
    uint32_t seen = 0;
    /** In which of the last looks it was seen; bit 0 is the latest. */
    uint64_t looks = 0;
    /** Since the latest look. */
    bool is_seen = false;
    bool counts = false;
    /** That it is there was told. */
    bool is_told = false;
  };

  /** A stay that is over. */
  struct Stay {
    std::string epc;
    uint64_t first, last;
    bool is_sure;
  };

  static constexpr uint32_t MAX_LEARN_S = 120;
  /** So many ended stays are kept. */
  static constexpr size_t MAX_LEFT = 50;
  static constexpr uint32_t FLASH_MS = 4000;
  static constexpr size_t MAX_TAGS = 100;
  static constexpr size_t MAX_LOOKS = 64;
  static constexpr int MIN_LOOKS = 3;
  /** The module has to start first. */
  static constexpr uint32_t LOOK_LIMIT_MS = 6000;
  /** So long it can be asked what was held to the reader when that was told. */
  static constexpr uint32_t NEAR_LASTS_MS = 10000;

  static int count(uint32_t bits) {
    int n = 0;
    for (; bits; bits &= bits - 1) n++;
    return n;
  }

  void read(uint32_t ms) {
    phase_ = Phase::READ;
    phase_until_ = now_ + ms;
  }

  /** Whether everything that lies there has been seen: after so long without a sign of it, a tag is not there. */
  bool is_complete() const {
    return reader.trouble() == Trouble::NONE && clock_ - known_since_ >= settings_.gone_ms &&
           (!is_full_ || clock_ - full_at_ >= settings_.gone_ms);
  }

  /** Room for one more: what was not seen for longest and does not count. */
  bool make_room() {
    if (tags_.size() < MAX_TAGS) return true;
    is_full_ = true;
    full_at_ = clock_;
    auto oldest = tags_.end();
    for (auto it = tags_.begin(); it != tags_.end(); ++it)
      if (!it->second.counts && now_ - it->second.last > settings_.look_every_ms * 2 &&
          (oldest == tags_.end() || now_ - it->second.last > now_ - oldest->second.last))
        oldest = it;
    if (oldest == tags_.end()) return false;
    tags_.erase(oldest);
    return true;
  }

  void saw(const std::string &epc) {
    auto found = tags_.find(epc);
    if (found == tags_.end()) {
      if (!make_room()) return;
      const bool is_sure = clock_ - known_since_ >= settings_.gone_ms;
      found = tags_.emplace(epc, Tag{clock_, clock_, is_sure, now_, rounds_, now_}).first;
      read(settings_.read_ms);
    }
    Tag &tag = found->second;
    if (rounds_ - tag.round >= settings_.away_rounds) {
      tag.came = clock_;
      tag.is_told = false;
      read(settings_.read_ms);
    }
    tag.round = rounds_;
    tag.last = now_;
    tag.is_seen = true;
    const uint32_t seconds = (now_ - tag.second) / 1000;
    tag.seen = (seconds > 31 ? 0 : tag.seen << seconds) | 1;
    tag.second += seconds * 1000;
  }

  void follow_trouble(uint32_t passed) {
    if (reader.trouble() != Trouble::NONE) {
      known_since_ = clock_;
      for (auto it = tags_.begin(); it != tags_.end();) {
        // What it cannot see has not left. But whether something new stays, it does not see either.
        it->second.last += passed;
        it = it->second.counts ? std::next(it) : tags_.erase(it);
      }
    }
    if (reader.trouble() == told_trouble_) return;
    if (reader.trouble() == Trouble::NONE) read(settings_.read_ms);
    is_due_ = true;
  }

  void look() {
    phase_ = Phase::LOOK;
    look_rounds_ = rounds_;
    phase_until_ = now_ + LOOK_LIMIT_MS;
    looked_ = now_;
  }

  void choose_phase() {
    if (reader.trouble() != Trouble::NONE) {
      // Only to find out whether it is back.
      look();
      return;
    }
    if (phase_ == Phase::REST) {
      if (reached(now_, phase_until_)) look();
      return;
    }
    const bool is_over = phase_ == Phase::LOOK && rounds_ - look_rounds_ >= settings_.look_rounds;
    if (!is_over && !reached(now_, phase_until_)) return;
    if (phase_ == Phase::READ) looked_ = now_;
    end_look();
    phase_ = Phase::REST;
    phase_until_ = looked_ + settings_.look_every_ms;
  }

  /** Whoever stands beside the basket is not in it: only what was seen again and again for some minutes counts. */
  void end_look() {
    looks_.insert(looks_.begin(), clock_);
    if (looks_.size() > MAX_LOOKS) looks_.pop_back();
    for (auto &[epc, tag] : tags_) {
      tag.looks = tag.looks << 1 | uint64_t(tag.is_seen);
      tag.is_seen = false;
      if (tag.counts || !stays(tag)) continue;
      tag.counts = true;
      has_arrival_ = true;
    }
  }

  bool stays(const Tag &tag) const {
    if (!(tag.looks & 1)) return false;
    int times = 0;
    for (size_t i = 0; i < looks_.size(); i++) {
      if (!(tag.looks >> i & 1)) continue;
      times++;
      const int all = int(i) + 1;
      if (looks_[0] - looks_[i] >= settings_.stay_ms && all >= MIN_LOOKS && times * 100 >= settings_.stay_percent * all)
        return true;
    }
    return false;
  }

  void forget() {
    for (auto it = tags_.begin(); it != tags_.end();) {
      if (now_ - it->second.last <= settings_.gone_ms) {
        ++it;
        continue;
      }
      const Tag &tag = it->second;
      if (tag.counts) {
        is_due_ = true;
        if (left_.size() >= MAX_LEFT) left_.erase(left_.begin());
        left_.push_back({it->first, tag.first, clock_ - (now_ - tag.last), tag.is_sure});
      }
      it = tags_.erase(it);
    }
    while (!left_.empty() && clock_ - left_.front().last > settings_.remember_ms) left_.erase(left_.begin());
  }

  std::vector<std::string> seen_now() const {
    std::vector<std::string> list;
    for (const auto &[epc, tag] : tags_)
      if (now_ - tag.last < settings_.near_ms && count(tag.seen & 0x1F) >= 2) list.push_back(epc);
    return list;
  }

  void report(Reason reason) {
    if (reason == Reason::ARRIVAL) has_arrival_ = false;
    reported_ = now_;
    told_trouble_ = reader.trouble();
    is_due_ = false;
    if (on_report) on_report(reason);
  }

  void tell_near() {
    auto near = seen_now();
    if (near != near_) {
      // Since when there is something that was not told yet.
      if (near_ == told_near_) near_open_ = now_;
      near_ = near;
      near_changed_ = now_;
    }
    const bool is_steady = now_ - near_changed_ >= settings_.steady_ms || now_ - near_open_ >= settings_.patience_ms;
    bool is_news = false;
    if (is_learning_) {
      is_news = near_ != told_near_ && is_steady && (told_near_.empty() || now_ - told_at_ >= settings_.gap_ms);
      if (is_news) is_settled_ = false;
      // Somebody may tap in the app only now.
      if (near_ == told_near_ && !is_settled_ && now_ - told_at_ >= settings_.again_ms) is_news = true;
    } else if (is_steady) {
      for (const auto &epc : near_) is_news = is_news || !tags_.at(epc).is_told;
    }
    if (!is_news) return;
    told_near_ = near_;
    told_at_ = now_;
    if (near_.empty()) return;
    for (const auto &epc : near_) tags_.at(epc).is_told = true;
    report(Reason::NEAR);
  }

  void tell() {
    tell_near();
    if (has_arrival_) report(Reason::ARRIVAL);
    if (is_due_ || now_ - reported_ >= settings_.report_every_ms) report(Reason::STATE);
  }

  void flash(uint32_t now, Light light) {
    is_flashing_ = true;
    flash_until_ = now + FLASH_MS;
    show(light);
  }

  void show(Light light) {
    if (light == light_) return;
    light_ = light;
    if (on_light) on_light(light);
  }

  const Settings &settings_;
  std::map<std::string, Tag> tags_;
  std::vector<Stay> left_;
  uint32_t now_ = 0;
  /** Like `now_`, but from 0 at the start and without beginning again after 49 days. */
  uint64_t clock_ = 0;
  /** Since when the reader sees what is there. */
  uint64_t known_since_ = 0;
  uint64_t full_at_ = 0;
  bool is_full_ = false;
  bool was_complete_ = false;
  Phase phase_ = Phase::REST;
  uint32_t phase_until_ = 0;
  uint32_t looked_ = 0;
  uint32_t rounds_ = 0;
  uint32_t look_rounds_ = 0;
  /** When the last looks ended, the latest first. */
  std::vector<uint64_t> looks_;
  bool has_arrival_ = false;
  bool is_due_ = false;
  uint32_t reported_ = 0;
  Trouble told_trouble_ = Trouble::NONE;
  bool is_learning_ = false;
  uint32_t learn_until_ = 0;
  std::vector<std::string> near_, told_near_;
  uint32_t near_changed_ = 0;
  uint32_t near_open_ = 0;
  uint32_t told_at_ = 0;
  bool is_settled_ = false;
  Light light_ = Light::OFF;
  bool is_flashing_ = false;
  uint32_t flash_until_ = 0;
};

}  // namespace esphome::korbleser
