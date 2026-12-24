#pragma once
#if (defined(DESK_ROBOT_STEPPER) && DESK_ROBOT_STEPPER) || \
    (defined(DESK_ROBOT_FULL_SENSORS) && DESK_ROBOT_FULL_SENSORS)
#include <Arduino.h>
#include <Wire.h>
#include "AccessoryReadings.h"
#include "Bmp280Math.h"
#include "GestureDecoder.h"
#include "Pn532Frames.h"
#include "HapticPulse.h"
#include "McpPortDirectionLock.h"
#ifndef DESK_ROBOT_ENABLE_HAPTIC
#define DESK_ROBOT_ENABLE_HAPTIC 0
#endif
namespace desk_robot {
// One optional mux operation per 12ms after the critical ranging pass.
// Reuses manufacturer register maps and Sensirion CRC, never Arduino libraries
// that block for entire gestures/multiple conversion cycles in the guard loop.
class AccessorySensors {
 public:
  // The live owner supplies its physical line / pin-matrix availability check.
  // Host protocol-only callers may omit it when no physical GPIO exists.
  bool begin(TwoWire& wire, bool (*bus_accessible)() = nullptr);
  // False means a shared mux/bus fault, not an absent optional sensor.
  // True on a skipped slot is not a fresh acquisition.
  // When lane 5 finishes mandatory GPIOA/GPIOB safety acquisition, optional
  // on_lane5_safety runs synchronously BEFORE haptic output or NFC transactions.
  using Lane5SafetyCallback = void (*)(const AccessoryReadings&, std::uint32_t, void*);
  void set_lane5_safety_callback(Lane5SafetyCallback cb, void* ctx = nullptr) {
    lane5_cb_ = cb;
    lane5_ctx_ = ctx;
  }
  bool poll(std::uint32_t now_ms, Lane5SafetyCallback on_lane5_safety = nullptr,
            void* on_lane5_ctx = nullptr);
  const AccessoryReadings& readings() const { return data_; }
  // No bus transaction: invalidate every cached conversion when another
  // shared client detects a held line or detached pin matrix.
  void invalidate_bus() { invalidate_cached(); }
  // Independent of successful downstream initialization and final close.
  bool mux_present() const { return mux_present_; }
  bool init_complete() const { return init_complete_; }
  // Local CAP1188 transition only. No speech/network motor commands.
  // Available solely in the isolated hardware one-shot lab build.
  bool request_haptic(std::uint32_t now_ms) {
#if DESK_ROBOT_ENABLE_HAPTIC
    return haptic_.request(now_ms);
#else
    (void)now_ms;
    return false;
#endif
  }
  // No I2C here: STOP must precede optional GPIOB service.
  void cancel_pending_haptic() {
#if DESK_ROBOT_ENABLE_HAPTIC
    haptic_.cancel_pending();
#endif
  }
  bool haptic_ready() const {
#if DESK_ROBOT_ENABLE_HAPTIC
    return haptic_.ready();
#else
    return false;
#endif
  }
  bool haptic_busy(std::uint32_t now_ms) const {
#if DESK_ROBOT_ENABLE_HAPTIC
    return haptic_.motion_inhibited(now_ms, haptic_needs_low_);
#else
    (void)now_ms;
    return false;
#endif
  }
  // Optional PN532 toy tag acquisition defaults OFF and requires explicit
  // runtime opt-in. Revoking consent retires any active scan immediately.
  void set_nfc_collection_enabled(bool enabled, std::uint32_t now_ms);
  bool nfc_collection_enabled() const { return nfc_collection_enabled_; }
 private:
  TwoWire* wire_ = nullptr;
  bool (*bus_accessible_)() = nullptr;
  Lane5SafetyCallback lane5_cb_ = nullptr;
  void* lane5_ctx_ = nullptr;
  bool bus_blocked_ = false;
  bool bus_available();
  bool mux_present_ = false;
  bool init_complete_ = false;
  std::uint8_t next_lane_ = 1;
  std::uint32_t last_ms_ = 0;
  bool started_ = false;
  bool monitor_reprime_ = false; // discard pre-transition INA226 CVRF
  bool monitor_config_valid_ = false;
  std::uint16_t monitor_config_ = 0;
#if DESK_ROBOT_ENABLE_HAPTIC
  HapticPulse haptic_{};
  bool haptic_needs_low_ = false;
  void haptic_step(std::uint32_t now_ms, std::uint32_t poll_entry_hw_ms);
#endif
  bool sht_pending_ = false;
  std::uint32_t sht_started_ = 0;
  bool apds_pgsat_pending_clear_ = false;
  bool ads_pending_ = false;
  std::uint8_t ads_channel_ = 0;
  std::uint32_t ads_started_ = 0;
  std::uint32_t last_fuel_conv_ms_ = 0;
  bool have_fuel_conv_ = false;
  AccessoryReadings data_{};
  enum class NfcStage : std::uint8_t {
    Disabled, StartSam, SamAck, SamResponse,
    StartRetry, RetryAck, RetryResponse, Idle, ScanAck, ScanResponse
  };
  NfcStage nfc_stage_ = NfcStage::Disabled;
  bool nfc_collection_enabled_ = false;
  bool nfc_pending_probe_ = false;
  bool nfc_probe_attempted_ = false;
  std::uint32_t nfc_phase_at_ms_ = 0;
  std::uint32_t nfc_last_scan_at_ms_ = 0;
  Bmp280Trim bmp_trim_{};
  GestureDecoder gesture_{};
  std::uint32_t last_gesture_poll_ms_ = 0;
  bool mux(std::uint8_t address, std::uint8_t mask);
  bool verified_mux(std::uint8_t address, std::uint8_t mask);
  void invalidate_cached();
  void reset_nfc_protocol(std::uint32_t now_ms);
  bool select(std::uint8_t lane);
  bool close();
  bool probe(std::uint8_t address);
  bool read(std::uint8_t address, std::uint8_t reg,
            std::uint8_t* dest, std::uint8_t count);
  bool read16(std::uint8_t address, std::uint8_t reg, std::uint16_t& result);
  bool write8(std::uint8_t address, std::uint8_t reg, std::uint8_t value);
  bool write16(std::uint8_t address, std::uint8_t reg, std::uint16_t value);
  bool write_command(std::uint8_t address, std::uint8_t command);
  void angle(std::uint8_t index, std::uint32_t now_ms);
  void gesture_proximity(std::uint32_t now_ms);
  bool configure_apds9960();
  void gesture_fifo(std::uint32_t now_ms);
  void force(std::uint32_t now_ms);
  void climate(std::uint32_t now_ms);
  bool configure_barometer(std::uint8_t address);
  void barometer(std::uint32_t now_ms);
  void power(std::uint32_t now_ms);
  McpPortDirectionLock mcp_ports_{};
  bool verify_mcp_ports();
  void dock_status(std::uint32_t now_ms);
  void optional_gpio(std::uint32_t now_ms); // slow MCP GPIOB0 reed, B1 PIR
  bool nfc_write(std::uint8_t command, const std::uint8_t* body, std::size_t size);
  int nfc_read(std::uint8_t* frame, std::uint8_t count); // 1 ready, 0 pending, -1 fault
  void nfc_poll(std::uint32_t now_ms);
};
} // namespace desk_robot
#endif
