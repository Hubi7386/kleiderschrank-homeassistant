#pragma once

#include "basket.h"

#include "esphome/components/api/custom_api_device.h"
#include "esphome/components/json/json_util.h"
#include "esphome/components/light/light_state.h"
#include "esphome/components/uart/uart.h"
#include "esphome/core/component.h"
#include "esphome/core/hal.h"

#include <vector>

namespace esphome::korbleser {

/** Connects the basket (basket.h, which knows nothing of ESPHome) to the pins, the light and Home Assistant. */
class Korbleser : public Component, public uart::UARTDevice, public api::CustomAPIDevice {
 public:
  void set_enable_pin(GPIOPin *pin) { this->enable_pin_ = pin; }
  void set_light(light::LightState *light) { this->light_ = light; }

  void setup() override;
  void loop() override;
  void dump_config() override;
  float get_setup_priority() const override { return setup_priority::DATA; }

  /** Can be changed while it runs; what they mean is in settings.h. */
  Settings settings;

  /** Somebody has pressed a button for it. */
  void learn() { this->basket_.learn(millis(), this->settings.learn_s); }
  void answer(const std::string &state, int seconds) { this->basket_.signal(millis(), state, seconds); }
  /** What lies in the basket, for the answer to Home Assistant. */
  void describe(JsonObject root) const;
  bool has_trouble() const { return this->basket_.reader.trouble() != Trouble::NONE; }

 protected:
  void send_(Reason reason);
  void shine_(Light light);

  Basket basket_{this->settings};
  GPIOPin *enable_pin_{nullptr};
  light::LightState *light_{nullptr};
  bool was_connected_{false};
  bool is_owed_{false};
  uint32_t connected_at_{0};
};

}  // namespace esphome::korbleser
