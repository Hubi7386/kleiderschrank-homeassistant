#include "korbleser.h"

#include "esphome/components/api/api_server.h"
#include "esphome/core/application.h"
#include "esphome/core/log.h"

namespace esphome::korbleser {

static const char *const TAG = "korbleser";
static const char *const EVENT = "esphome.waeschekorb";
/** Home Assistant takes events only a moment after it has connected. */
static const uint32_t AFTER_CONNECT_MS = 5000;

static const char *name_of(Trouble trouble) {
  switch (trouble) {
    case Trouble::SILENT:
      return "silent";
    case Trouble::REGION:
      return "region";
    case Trouble::COMMAND:
      return "command";
    default:
      return "";
  }
}

void Korbleser::setup() {
  if (this->enable_pin_ != nullptr)
    this->enable_pin_->setup();
  auto &reader = this->basket_.reader;
  reader.write = [this](const std::string &text) {
    this->write_array(reinterpret_cast<const uint8_t *>(text.data()), text.size());
  };
  reader.enable = [this](bool on) {
    if (this->enable_pin_ != nullptr)
      this->enable_pin_->digital_write(on);
  };
  // To see on the spot what the module really answers: set the level of the log to VERBOSE.
  reader.on_line = [](const std::string &line) { ESP_LOGV(TAG, "Module: %s", line.c_str()); };
  this->basket_.on_report = [this](Reason reason) { this->send_(reason); };
  this->basket_.on_light = [this](Light light) { this->shine_(light); };
  this->basket_.begin(millis());
}

void Korbleser::loop() {
  const uint32_t now = millis();
  while (this->available()) {
    uint8_t byte;
    if (!this->read_byte(&byte))
      break;
    this->basket_.reader.feed(byte, now);
  }
  this->basket_.loop(now);

  const bool is_connected = api::global_api_server->is_connected();
  if (is_connected && !this->was_connected_) {
    this->connected_at_ = now;
    this->is_owed_ = true;
  }
  this->was_connected_ = is_connected;
  // Whatever happened without Home Assistant is in the list.
  if (is_connected && this->is_owed_ && now - this->connected_at_ >= AFTER_CONNECT_MS) {
    this->is_owed_ = false;
    this->basket_.report_soon();
  }
}

void Korbleser::send_(Reason reason) {
  if (!api::global_api_server->is_connected())
    return;
  // Only that there is news. Home Assistant writes events into its database, so the tags are not in here.
  this->fire_homeassistant_event(EVENT, {
                                            {"reader", App.get_name().str()},
                                            {"reason", reason == Reason::ARRIVAL ? "arrival"
                                                       : reason == Reason::NEAR  ? "near"
                                                                                 : "state"},
                                        });
}

void Korbleser::describe(JsonObject root) const {
  const State state = this->basket_.state();
  auto tags = root["tags"].to<JsonArray>();
  for (const auto &one : state.tags) {
    auto tag = tags.add<JsonObject>();
    tag["tag"] = one.epc;
    tag["age"] = one.age_s;
    tag["sure"] = one.is_sure;
  }
  auto left = root["left"].to<JsonArray>();
  for (const auto &one : state.left) {
    auto tag = left.add<JsonObject>();
    tag["tag"] = one.epc;
    tag["age"] = one.age_s;
    tag["gone"] = one.gone_s;
    tag["sure"] = one.is_sure;
  }
  auto seen = root["seen"].to<JsonArray>();
  for (const auto &epc : state.seen)
    seen.add(epc);
  auto near = root["near"].to<JsonArray>();
  for (const auto &one : state.near) {
    auto tag = near.add<JsonObject>();
    tag["tag"] = one.epc;
    tag["age"] = one.age_s;
  }
  root["complete"] = state.is_complete;
  root["learning"] = state.is_learning;
  root["trouble"] = name_of(state.trouble);
}

void Korbleser::shine_(Light light) {
  if (this->light_ == nullptr)
    return;
  if (light == Light::OFF) {
    auto call = this->light_->turn_off();
    call.set_transition_length(300);
    call.perform();
    return;
  }
  auto call = this->light_->turn_on();
  call.set_transition_length(300);
  switch (light) {
    case Light::CONNECTED:
      call.set_rgb(0.1f, 1.0f, 0.2f);
      call.set_brightness(0.6f);
      break;
    case Light::SEVERAL:
      call.set_rgb(1.0f, 0.4f, 0.0f);
      call.set_brightness(0.6f);
      break;
    case Light::TROUBLE:
      call.set_rgb(1.0f, 0.0f, 0.0f);
      call.set_brightness(0.15f);
      break;
    default:
      call.set_rgb(1.0f, 1.0f, 1.0f);
      call.set_brightness(0.35f);
  }
  call.perform();
}

void Korbleser::dump_config() {
  ESP_LOGCONFIG(TAG, "Basket reader:");
  LOG_PIN("  Enable pin: ", this->enable_pin_);
  ESP_LOGCONFIG(TAG, "  Read command: %s\n  Region: %d\n  Power: %d dBm", this->settings.read_command.c_str(),
                this->settings.region, this->settings.power_dbm);
}

}  // namespace esphome::korbleser
