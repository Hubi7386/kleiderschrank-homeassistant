"""UHF reader of the laundry basket: tells Home Assistant which tags lie in it."""

import esphome.codegen as cg
from esphome.components import light, uart
import esphome.config_validation as cv
from esphome.const import CONF_ENABLE_PIN, CONF_ID, CONF_LIGHT
from esphome import pins

DEPENDENCIES = ["api", "uart"]
AUTO_LOAD = ["json"]

korbleser_ns = cg.esphome_ns.namespace("korbleser")
Korbleser = korbleser_ns.class_("Korbleser", cg.Component, uart.UARTDevice)

CONFIG_SCHEMA = (
    cv.Schema(
        {
            cv.GenerateID(): cv.declare_id(Korbleser),
            # Without it the module has to be switched on by its wiring, and cannot be started again when silent.
            cv.Optional(CONF_ENABLE_PIN): pins.gpio_output_pin_schema,
            cv.Optional(CONF_LIGHT): cv.use_id(light.LightState),
        }
    )
    .extend(cv.COMPONENT_SCHEMA)
    .extend(uart.UART_DEVICE_SCHEMA)
)


async def to_code(config):
    var = cg.new_Pvariable(config[CONF_ID])
    await cg.register_component(var, config)
    await uart.register_uart_device(var, config)
    if CONF_ENABLE_PIN in config:
        cg.add(
            var.set_enable_pin(await cg.gpio_pin_expression(config[CONF_ENABLE_PIN]))
        )
    if CONF_LIGHT in config:
        cg.add(var.set_light(await cg.get_variable(config[CONF_LIGHT])))
