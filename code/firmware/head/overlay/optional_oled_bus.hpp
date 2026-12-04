#pragma once

#include <driver/i2c_master.h>
#include <esp_err.h>
#include <esp_lcd_panel_io.h>
#include <esp_lcd_panel_ops.h>
#include <esp_log.h>

namespace desk_robot {

inline void ReleaseOptionalOledHardware(
    const char* tag, i2c_master_bus_handle_t& bus,
    esp_lcd_panel_io_handle_t& io, esp_lcd_panel_handle_t& panel) {
    if (panel != nullptr) {
        const auto error = esp_lcd_panel_del(panel);
        if (error != ESP_OK) {
            ESP_LOGW(tag, "OLED panel teardown failed: %s", esp_err_to_name(error));
            return;
        }
        panel = nullptr;
    }
    if (io != nullptr) {
        const auto error = esp_lcd_panel_io_del(io);
        if (error != ESP_OK) {
            ESP_LOGW(tag, "OLED I/O teardown failed: %s", esp_err_to_name(error));
            return;
        }
        io = nullptr;
    }
    if (bus != nullptr) {
        const auto error = i2c_del_master_bus(bus);
        if (error != ESP_OK) {
            ESP_LOGW(tag, "OLED bus teardown failed: %s", esp_err_to_name(error));
            return;
        }
        bus = nullptr;
    }
}

}  // namespace desk_robot
