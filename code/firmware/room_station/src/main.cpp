// One shared stationary USB room sensor, NOT a sixth robot or motor owner.
// Reuse pinned upstream Sensirion SCD4x and Adafruit BME68x/AMG88xx Arduino drivers,
// plus Hi-Link LD2410C UART framing parsed through RadarDataFrameGate.
// Existing Adafruit Feather nRF52840 / XIAO nRF52840.
// These are read-only environmental / proximity observations. No person
// identity, medical claims, motor command, battery or charger control.
// Hardware, serial electrical levels, I2C fit, gas warmup and thermal
// calibration still need a physical one-unit trial.
#include <Arduino.h>
#include <Adafruit_TinyUSB.h>
#include <nrf.h>
#include <Wire.h>
#include <SensirionI2cScd4x.h>
#include <Adafruit_BME680.h>
#include <Adafruit_AMG88xx.h>
#include <math.h>
#include <string.h>
#include "thermal_pixels.h"
#include "soil_sample.h"
#include "radar_sample_clock.h"
#include "radar_data_frame_gate.h"
#include "scd_sample_freshness.h"
#include "bme_completed_sample.h"
#include "usb_epoch_sync.h"
#include "thermal_consent_gate.h"
#include "sensor_recovery.h"

#ifndef ROOM_SOIL_FITTED
#define ROOM_SOIL_FITTED 0
#endif

#ifndef ROOM_AMG_FITTED
#define ROOM_AMG_FITTED 0
#endif

// Pinned Seeed XIAO nRF52840 Uart.cpp maps baud > 250000..460800 to Baud460800,
// so factory-default 256000 cannot be selected by requesting 256000 on Serial1.
// Configure the LD2410C to 115200 8N1 (or another common UARTE rate) before use.
#ifndef ROOM_RADAR_BAUD
#define ROOM_RADAR_BAUD 115200UL
#endif
static_assert(ROOM_RADAR_BAUD == 9600UL || ROOM_RADAR_BAUD == 19200UL ||
                  ROOM_RADAR_BAUD == 38400UL || ROOM_RADAR_BAUD == 57600UL ||
                  ROOM_RADAR_BAUD == 115200UL || ROOM_RADAR_BAUD == 230400UL,
              "ROOM_RADAR_BAUD must match a standard nRF52840 UARTE and LD2410C rate");

namespace {
// nRF52840 WDT: run during sleep and debugger halt; timeout is
// (CRV + 1) / 32768 seconds. Feed only after the main loop returns
// from all synchronous bus operations. No timer/ISR can mask a hang.
class RoomLoopWatchdog {
 public:
  template <typename Registers>
  bool begin(Registers& regs) {
    if (!regs.RUNSTATUS) {
      regs.CONFIG = kRunDuringSleepAndHalt;
      regs.CRV = kReloadTicks;
      regs.RREN = 1U;
      regs.TASKS_START = 1U;
    }
    // A soft reset can preserve the watchdog. Do not overwrite locked
    // registers or feed another configuration's reload channels.
    ready_ = regs.CONFIG == kRunDuringSleepAndHalt &&
        regs.CRV == kReloadTicks && regs.RREN == 1U;
    return ready_;
  }
  template <typename Registers>
  void completed_pass(Registers& regs) const {
    if (ready_) regs.RR[0] = 0x6E524635U;
  }

 private:
  static constexpr uint32_t kRunDuringSleepAndHalt = 0x09U;
  static constexpr uint32_t kReloadTicks = 4U * 32768U - 1U;
  bool ready_ = false;
};
RoomLoopWatchdog room_watchdog;
bool room_watchdog_ready = false;

// Keep report formatting off the USB endpoint. The pinned TinyUSB CDC
// write() spins while DTR remains asserted and its TX FIFO is full.
constexpr size_t kMaxUsbLineBytes = 1536;
constexpr size_t kUsbWriteChunkBytes = 64;
class RoomUsbLine final : public Print {
 public:
  using Print::write;
  size_t write(uint8_t value) override {
    if (used_ == sizeof(bytes_)) {
      overflow_ = true;
      return 0;
    }
    bytes_[used_++] = value;
    return 1;
  }
  void reset() { used_ = 0; overflow_ = false; }
  bool valid() const {
    return !overflow_ && used_ != 0 && bytes_[used_ - 1] == '\n';
  }
  size_t size() const { return used_; }
  const uint8_t* data() const { return bytes_; }

 private:
  uint8_t bytes_[kMaxUsbLineBytes] = {};
  size_t used_ = 0;
  bool overflow_ = false;
};

// One in-flight line and the latest waiting SYNC ACK. A new challenge
// retires any line that has not started; a partially sent line finishes
// first. The leading ACK newline isolates any interrupted USB line, and
// the host discards everything before its matching nonce.
class RoomUsbTx {
 public:
  void queue_ack(const char* token) {
    memcpy(ack_, "\nSYNC_ACK ", 10);
    memcpy(ack_ + 10, token, 16);
    ack_[26] = '\r';
    ack_[27] = '\n';
    ack_pending_ = true;
    if (sent_ == 0) {
      pending_size_ = 0;
      pending_thermal_ = false;
      pending_thermal_gen_ = 0;
    }
  }
  void retire_thermal_report() {
    if (!pending_size_ || !pending_thermal_) return;
    if (sent_ > 0) resync_newline_ = true;
    pending_size_ = sent_ = 0;
    pending_thermal_ = false;
    pending_thermal_gen_ = 0;
    memset(pending_, 0, sizeof(pending_));
  }
  bool queue_report(const RoomUsbLine& line, bool contains_thermal = false,
                    uint32_t consent_gen = 0) {
    if (pending_size_ || ack_pending_ || !line.valid()) return false;
    memcpy(pending_, line.data(), line.size());
    pending_size_ = line.size();
    pending_thermal_ = contains_thermal;
    pending_thermal_gen_ = contains_thermal ? consent_gen : 0;
    return true;
  }
  template <typename Port>
  void step(Port& port, bool thermal_allowed, uint32_t consent_gen) {
    if (pending_size_ && pending_thermal_ &&
        (!thermal_allowed || consent_gen != pending_thermal_gen_)) {
      retire_thermal_report();
    }
    step(port);
  }
  template <typename Port>
  void step(Port& port) {
    if (!port) {
      pending_size_ = sent_ = 0;
      pending_thermal_ = false;
      pending_thermal_gen_ = 0;
      resync_newline_ = false;
      ack_pending_ = false;
      return;
    }
    if (!pending_size_) {
      if (ack_pending_) {
        memcpy(pending_, ack_, sizeof(ack_));
        pending_size_ = sizeof(ack_);
        pending_thermal_ = false;
        pending_thermal_gen_ = 0;
        resync_newline_ = false;
        ack_pending_ = false;
      } else {
        return;
      }
    }
    if (resync_newline_) {
      if (port.availableForWrite() <= 0) return;
      const uint8_t nl = '\n';
      if (port.write(&nl, 1) == 1) {
        port.flush();
        resync_newline_ = false;
      }
      return;
    }
    const int capacity = port.availableForWrite();
    if (capacity <= 0) return;
    size_t count = pending_size_ - sent_;
    if (count > static_cast<size_t>(capacity))
      count = static_cast<size_t>(capacity);
    if (count > kUsbWriteChunkBytes) count = kUsbWriteChunkBytes;
    // This is the station's sole CDC writer. Never request more than the
    // current FIFO space, and keep any short-write suffix for a later loop.
    const size_t written = port.write(pending_ + sent_, count);
    sent_ += written;
    if (written) port.flush();
    if (sent_ == pending_size_) {
      pending_size_ = sent_ = 0;
      pending_thermal_ = false;
      pending_thermal_gen_ = 0;
    }
  }

 private:
  uint8_t pending_[kMaxUsbLineBytes] = {};
  size_t pending_size_ = 0;
  size_t sent_ = 0;
  bool pending_thermal_ = false;
  uint32_t pending_thermal_gen_ = 0;
  bool resync_newline_ = false;
  uint8_t ack_[28] = {};
  bool ack_pending_ = false;
};
RoomUsbLine telemetry;
RoomUsbTx usb_tx;

// The Feather core initializes Serial as the first (and only station) CDC
// interface. Use TinyUSB's single-attempt API instead of Arduino write(),
// which loops until every requested byte is accepted or DTR drops.
class RoomUsbPort {
 public:
  explicit operator bool() const { return tud_cdc_connected(); }
  int availableForWrite() const { return tud_cdc_write_available(); }
  size_t write(const uint8_t* bytes, size_t count) const {
    return tud_cdc_write(bytes, count);
  }
  void flush() const { tud_cdc_write_flush(); }
};
RoomUsbPort usb_port;

constexpr uint32_t kReportMs = 1000;
constexpr uint32_t kScdStaleMs = 8500;
constexpr uint32_t kBmeStaleMs = 3000;
constexpr uint32_t kRadarStaleMs = 3000;
constexpr uint32_t kThermalStaleMs = 3000;
// Panasonic AMG88xx datasheet typical cold-start output stabilization floor
// (distinct from the 250 ms register/two-frame interface wait). Not a
// guaranteed accuracy bound; physical carrier measurement is still required.
constexpr uint32_t kAmgStabilizeMs = 15000;
// 868hhEn (EXP-026): intra-scan abandonment threshold checked between
// 16-byte chunk transfers, NOT a hard I2C transaction deadline on pinned
// Adafruit nRF52 1.6.1 Wire (whose TX/RX/STOP loops wait synchronously).
constexpr uint32_t kThermalScanMaxMs = 250;
constexpr uint32_t kScdNoSampleMs = 15000;
constexpr uint8_t kBmePrimary = 0x77;
constexpr uint8_t kBmeAlternate = 0x76;
constexpr uint8_t kAmgAddress = 0x69;
// Common 3.3V I2C bus: SCD40 = 0x62, BME688 = 0x77/0x76, AMG8833 = 0x69.
// LD2410C uses a separate 3.3V UART on Serial1 at ROOM_RADAR_BAUD (default
// 115200 8N1 for pinned Seeed nRF52840 UARTE compatibility); its power rail
// and TX/RX exact voltage/pin orientation require the carrier schematic.
SensirionI2cScd4x scd;
Adafruit_BME680 bme(&Wire);
// Adapt the pinned AMG88xx initialization to checked, staged I2C writes.
// Panasonic Grid-EYE I2C interface (I2C_interface.pdf), power/reset sequence:
// after sleep -> normal wait 50 ms; initial reset -> flag reset wait 2 ms;
// wait more than two frame periods before using pixels. Explicitly establish
// sleep before waking because a previous failed recovery may leave any mode.
class AmgRecovery {
 public:
  void begin() { phase_ = Phase::normalize; ready_ = false; }
  void reset() { phase_ = Phase::idle; ready_ = false; }
  bool active() const { return phase_ != Phase::idle; }
  bool take_ready() {
    const bool ready = ready_;
    ready_ = false;
    return ready;
  }
  template <typename WireLike>
  bool step(WireLike& wire, uint32_t now) {
    if (phase_ == Phase::idle) return false;
    const uint32_t elapsed = now - phase_ms_;
    if (phase_ == Phase::settle) {
      if (elapsed >= 250U) {
        phase_ = Phase::idle;
        ready_ = true;
      }
      return false;
    }
    if ((phase_ == Phase::sleep || phase_ == Phase::initial_reset) &&
        elapsed < 50U) return false;
    if ((phase_ == Phase::wake || phase_ == Phase::flag_reset) &&
        elapsed < 2U) return false;
    uint8_t reg = 0, value = 0;
    Phase next = Phase::idle;
    switch (phase_) {
      case Phase::normalize:
        reg = AMG88xx_PCTL; value = AMG88xx_NORMAL_MODE;
        next = Phase::sleep; break;
      case Phase::sleep:
        reg = AMG88xx_PCTL; value = 0x10; // Panasonic sleep mode
        next = Phase::wake; break;
      case Phase::wake:
        reg = AMG88xx_PCTL; value = AMG88xx_NORMAL_MODE;
        next = Phase::initial_reset; break;
      case Phase::initial_reset:
        reg = AMG88xx_RST; value = AMG88xx_INITIAL_RESET;
        next = Phase::flag_reset; break;
      case Phase::flag_reset:
        reg = AMG88xx_RST; value = AMG88xx_FLAG_RESET;
        next = Phase::interrupt; break;
      case Phase::interrupt:
        reg = AMG88xx_INTC; value = 0;
        next = Phase::rate; break;
      case Phase::rate:
        reg = AMG88xx_FPSC; value = AMG88xx_FPS_10;
        next = Phase::settle; break;
      default: return false;
    }
    wire.beginTransmission(kAmgAddress);
    const bool reg_ok = wire.write(reg) == 1;
    const bool value_ok = wire.write(value) == 1;
    const int result = wire.endTransmission();
    phase_ = reg_ok && value_ok && result == 0 ? next : Phase::idle;
    phase_ms_ = millis();
    return true;
  }

 private:
  enum class Phase : uint8_t {
    idle, normalize, sleep, wake, initial_reset, flag_reset, interrupt, rate, settle
  };
  Phase phase_ = Phase::idle;
  uint32_t phase_ms_ = 0;
  bool ready_ = false;
};
AmgRecovery amg_recovery;
// Bound UART draining per loop pass while recognizing complete validated
// LD2410C data frames. A stray UART byte or command ACK must not refresh
// the timestamp of cached target data.
class RadarUartReader {
 public:
  explicit RadarUartReader(Stream& source) : source_(source) {}
  bool poll(uint32_t now_ms) {
    gate_.expire_partial(now_ms, kRadarStaleMs);
    const bool service_gap =
        has_last_poll_ && (now_ms - last_poll_ms_ > kRadarStaleMs);
    last_poll_ms_ = now_ms;
    has_last_poll_ = true;
    if (service_gap) {
      gate_.reset_partial();
      backlog_discarded_ = true;
      for (int remaining = kReadBudget;
           remaining > 0 && source_.available() > 0; --remaining) {
        if (source_.read() < 0) break;
      }
      return false;
    }
    backlog_discarded_ = false;
    bool completed = false;
    for (int remaining = kReadBudget;
         remaining > 0 && source_.available() > 0; --remaining) {
      const int value = source_.read();
      if (value < 0) break;
      if (gate_.consume_at(static_cast<uint8_t>(value), now_ms, kRadarStaleMs)) {
        completed = true;
        completed_sample_ms_ = gate_.completed_start_ms();
      }
    }
    return completed;
  }
  bool take_service_gap() {
    const bool gap = backlog_discarded_;
    backlog_discarded_ = false;
    return gap;
  }
  uint32_t completed_sample_ms() const { return completed_sample_ms_; }
  const desk_robot_room::RadarTargetSample& completed_sample() const {
    return gate_.completed_sample();
  }

 private:
  static constexpr int kReadBudget = 128;
  Stream& source_;
  desk_robot_room::RadarDataFrameGate gate_;
  bool has_last_poll_ = false;
  bool backlog_discarded_ = false;
  uint32_t last_poll_ms_ = 0;
  uint32_t completed_sample_ms_ = 0;
};
RadarUartReader radar_uart(Serial1);
desk_robot_room::RadarSampleClock radar_sample_clock;
desk_robot_room::RadarTargetSample radar_completed;
desk_robot_room::UsbEpochSync usb_epoch_sync;
desk_robot_room::ThermalConsentGate thermal_consent;
desk_robot_room::SensorRecoverySchedule sensor_recovery;
bool scd_started = false;
bool scd_stop_pending = false;
bool scd_valid = false;
bool scd_asc_known = false;
bool scd_asc_enabled = false;
uint32_t scd_stop_ms = 0;
uint32_t scd_started_ms = 0;
bool bme_started = false;
bool bme_pending = false;
uint8_t bme_address = 0;
uint8_t bme_variant_id = 0;
bool bme_variant_known = false;
uint32_t bme_last_start_ms = 0;
desk_robot_room::BmeCompletedSample bme_completed;
bool amg_started = false;
bool amg_stabilized = false;
uint32_t amg_ready_ms = 0;
uint16_t co2_ppm = 0;
float scd_temp = 0, scd_humidity = 0;
uint32_t last_scd_ms = 0;
uint32_t last_report_ms = 0;
uint32_t sequence = 0;
float thermal[AMG88xx_PIXEL_ARRAY_SIZE] = {};
float thermal_staging[AMG88xx_PIXEL_ARRAY_SIZE] = {};
bool thermal_valid = false, thermal_scan_active = false;
bool thermal_ever_requested = false;
uint8_t thermal_next_chunk = 0;
uint32_t thermal_requested_ms = 0, thermal_started_ms = 0;
uint32_t thermal_sample_ms = 0;

bool finite_temperature(float temp) {
  return isfinite(temp) && temp >= -40.0f && temp <= 125.0f;
}
bool bme_temperature_valid(float temp) {
  return isfinite(temp) && temp >= -40.0f && temp <= 85.0f;
}
void jsbool(bool value) { telemetry.print(value ? F("true") : F("false")); }
void number(float value, int decimals = 2) {
  // Only call after validating isfinite. Never emit NaN/Infinity JSON tokens.
  telemetry.print(value, decimals);
}
void scd_step(uint32_t now) {
  if (scd_started) {
    bool ready = false;
    const int readiness_status = scd.getDataReadyStatus(ready);
    bool measurement_valid = false;
    if (readiness_status == 0 && ready) {
      uint16_t ppm = 0;
      float t = 0, rh = 0;
      measurement_valid = scd.readMeasurement(ppm, t, rh) == 0 &&
          ppm > 0 && ppm <= 40000 && finite_temperature(t) &&
          isfinite(rh) && rh >= 0 && rh <= 100;
      if (measurement_valid) {
        co2_ppm = ppm;
        scd_temp = t;
        scd_humidity = rh;
        last_scd_ms = millis();
        sensor_recovery.record_success(desk_robot_room::SensorRecoverySchedule::kScd);
      }
    }
    now = millis();
    // A read/transport failure or missing conversions after a sensor reset
    // retires this SCD generation. Do not publish cached pre-reset CO2.
    scd_valid = desk_robot_room::scd_sample_valid_after_poll(
        scd_valid, readiness_status, ready, measurement_valid);
    if (readiness_status != 0 || (ready && !measurement_valid) ||
        (now - scd_started_ms >= kScdNoSampleMs &&
         (!scd_valid || now - last_scd_ms >= kScdNoSampleMs))) {
      scd_started = false;
      scd_valid = false;
      scd_asc_known = false;
      scd_asc_enabled = false;
    }
  }
}
void scd_observation(uint32_t now) {
  const bool fresh = scd_started && scd_valid && now - last_scd_ms <= kScdStaleMs;
  telemetry.print(F("\"scd40\":{\"valid\":")); jsbool(fresh);
  if (fresh) {
    telemetry.print(F(",\"sample_ms\":")); telemetry.print(last_scd_ms);
    telemetry.print(F(",\"co2_ppm\":")); telemetry.print(co2_ppm);
    telemetry.print(F(",\"temp_c\":")); number(scd_temp);
    telemetry.print(F(",\"humidity_pct\":")); number(scd_humidity);
    if (scd_asc_known) {
      telemetry.print(F(",\"asc_enabled\":")); jsbool(scd_asc_enabled);
    }
    telemetry.print(F(",\"asc_exposure_verified\":false"));
  }
  telemetry.print('}');
}
// Pinned Adafruit BME680 v2.0.5: beginReading starts a forced conversion;
// remainingReadingMillis is nonblocking, and endReading must run only at
// reading_complete. The LD2410C UART must remain serviced while the
// BME688 gas heater and oversampling complete.
void bme_step(uint32_t now) {
  if (!bme_started) return;
  if (!bme_pending) {
    // Adafruit_BME680 2.0.5 reserves zero for both _meas_start and a
    // failed beginReading(). A completion deadline of zero leaves the
    // private driver clock pending even after begin() re-probes the chip.
    // Avoid new conversions around rollover; the four-second loop WDT
    // plus the sub-second configured conversion fit within this guard.
    // Other sensors keep running and the old BME tuple expires normally.
    if (now == 0U || now >= UINT32_MAX - 5000U) return;
    if (bme_last_start_ms != 0 && now - bme_last_start_ms < kReportMs)
      return;
    bme_last_start_ms = now;
    // Pinned Adafruit_BME680 2.0.5 endReading() returns true even when
    // n_fields == 0; in that case its public values remain unchanged.
    // Poison every scratch field so a partial or empty conversion cannot
    // borrow a plausible value from the preceding completed sample.
    bme.temperature = NAN;
    bme.humidity = NAN;
    bme.pressure = 0;
    bme.gas_resistance = 0;
    bme_pending = bme.beginReading() != 0U;
    if (!bme_pending) {
      bme_completed.invalidate();
      bme_started = false;
    }
    return;
  }
  const int remaining = bme.remainingReadingMillis();
  if (remaining > Adafruit_BME680::reading_complete) return;
  bme_pending = false;
  if (remaining != Adafruit_BME680::reading_complete || !bme.endReading()) {
    bme_completed.invalidate();
    bme_started = false;
    return;
  }
  // A delayed loop or bus read must not relabel old measurements as fresh.
  const bool complete = millis() - bme_last_start_ms <= kBmeStaleMs
      && bme_temperature_valid(bme.temperature)
      && isfinite(bme.humidity) && bme.humidity >= 0 && bme.humidity <= 100
      // Match the Mac room decoder. An out-of-range BME must not
      // poison the entire USB frame and hide independent room sensors.
      && bme.pressure >= 30000U && bme.pressure <= 110000U
      && bme.gas_resistance >= 1U
      && bme.gas_resistance <= 1000000000U;
  if (complete) {
    // Publish the complete tuple with its conservative acquisition start time.
    // Upstream scratch may be reset while the next conversion is pending.
    bme_completed.publish(bme.temperature, bme.humidity,
                          static_cast<float>(bme.pressure),
                          bme.gas_resistance, bme_last_start_ms);
    sensor_recovery.record_success(desk_robot_room::SensorRecoverySchedule::kBme);
  } else {
    bme_completed.invalidate();
    bme_started = false;
  }
}
void bme_observation(uint32_t now) {
  // Serial reporting never starts or waits for a gas conversion.
  // Preserve the last completed tuple's acquisition start, not the report time.
  const bool fresh = bme_completed.fresh(now, kBmeStaleMs);
  telemetry.print(F("\"bme688\":{\"valid\":")); jsbool(fresh);
  if (fresh) {
    if (bme_address != 0) {
      telemetry.print(F(",\"address\":")); telemetry.print(bme_address);
    }
    if (bme_variant_known) {
      telemetry.print(F(",\"variant_id\":")); telemetry.print(bme_variant_id);
    }
    telemetry.print(F(",\"sample_ms\":")); telemetry.print(bme_completed.sample_ms);
    telemetry.print(F(",\"temp_c\":")); number(bme_completed.temperature_c);
    telemetry.print(F(",\"humidity_pct\":")); number(bme_completed.humidity_pct);
    telemetry.print(F(",\"pressure_pa\":")); number(bme_completed.pressure_pa, 0);
    telemetry.print(F(",\"gas_ohms\":")); telemetry.print(bme_completed.gas_ohms);
    // Gas resistance is raw resistance, never calibrated VOC or AQI.
  }
  telemetry.print('}');
}
void radar_observation(uint32_t now) {
  // Validated data-frame timing owns radar freshness directly. Expire the
  // completed tuple locally; an echo is not authentication or human ID.
  const bool connected = radar_sample_clock.fresh(now, kRadarStaleMs);
  telemetry.print(F("\"ld2410c\":{\"valid\":")); jsbool(connected);
  if (connected) {
    telemetry.print(F(",\"sample_ms\":"));
    telemetry.print(radar_sample_clock.sample_ms());
    telemetry.print(F(",\"presence\":")); jsbool(radar_completed.presence);
    telemetry.print(F(",\"stationary\":")); jsbool(radar_completed.stationary);
    telemetry.print(F(",\"moving\":")); jsbool(radar_completed.moving);
    telemetry.print(F(",\"stationary_cm\":"));
    telemetry.print(radar_completed.stationary_cm);
    telemetry.print(F(",\"moving_cm\":")); telemetry.print(radar_completed.moving_cm);
  }
  telemetry.print('}');
}
#if ROOM_SOIL_FITTED
desk_robot_room::SoilSample soil_sample;
uint32_t soil_sample_ms = 0;
#endif
void soil_step() {
#if ROOM_SOIL_FITTED
  // Three actual ADC acquisitions with a bounded burst duration and
  // burst-start timestamp provenance; no moisture calibration is inferred.
  const auto timed = desk_robot_room::read_timed_soil_sample(
      []() { return analogRead(A0); }, []() { return millis(); },
      desk_robot_room::kSoilBurstMaxMs);
  soil_sample.valid = timed.valid;
  soil_sample.raw_adc = timed.raw_adc;
  soil_sample_ms = timed.sample_ms;
#endif
}
void soil_observation(uint32_t now) {
  telemetry.print(F("\"soil\":{\"valid\":"));
#if ROOM_SOIL_FITTED
  const bool fresh = soil_sample.valid && now - soil_sample_ms <= kReportMs;
  jsbool(fresh);
  if (fresh) {
    telemetry.print(F(",\"sample_ms\":")); telemetry.print(soil_sample_ms);
    telemetry.print(F(",\"raw_adc\":")); telemetry.print(soil_sample.raw_adc);
  }
#else
  (void)now;
  jsbool(false);
#endif
  // SEN0193 has analog AOUT only. Stable midscale ADC data cannot prove a
  // connected probe: retain raw diagnostics for calibration capture, but do
  // not authorize a moisture interpretation without independent evidence.
  telemetry.print(F(",\"moisture_valid\":false"));
  telemetry.print('}');
}
// The pinned Adafruit AMG88xx readPixels() returns void and its underlying
// I2C read discards transfer failure. Reject a partial/failed pixel frame.
// Retain Adafruit's register definitions and its contiguous pixel
// register layout and the portable tested eight 16-byte read helper.
// This stationary sensor never authorizes motor or charging commands.
// Read only one 16-byte I2C chunk per loop iteration. The LD2410C
// UART (ROOM_RADAR_BAUD) needs service between transfers; do not block it
// through eight sensor transactions inside one JSON report.
void revoke_thermal_scan() {
  thermal_scan_active = false;
  thermal_valid = false;
  thermal_ever_requested = false;
  thermal_next_chunk = 0;
  thermal_requested_ms = thermal_started_ms = thermal_sample_ms = 0;
  amg_started = false;
  amg_stabilized = false;
  amg_ready_ms = 0;
  amg_recovery.reset();
  memset(thermal, 0, sizeof(thermal));
  memset(thermal_staging, 0, sizeof(thermal_staging));
}
void thermal_step(uint32_t now) {
  if (!ROOM_AMG_FITTED || !thermal_consent.allowed() || !amg_started) {
    if (!thermal_consent.allowed()) revoke_thermal_scan();
    return;
  }
  if (!amg_stabilized) {
    if (now - amg_ready_ms < kAmgStabilizeMs) return;
    amg_stabilized = true;
  }
  if (!thermal_scan_active) {
    if (thermal_ever_requested && now - thermal_requested_ms < kReportMs)
      return;
    thermal_ever_requested = true;
    thermal_requested_ms = thermal_started_ms = now;
    thermal_next_chunk = 0;
    thermal_scan_active = true;
  }
  // A stalled or partially missing scan is not a completed frame.
  // These are sequential pixel readings, not a simultaneous thermal image.
  // kThermalScanMaxMs is a scan abandonment threshold only, not an I2C bus timeout.
  const bool chunk_ok = now - thermal_started_ms < kThermalScanMaxMs &&
      desk_robot_room::read_thermal_chunk(
          Wire, kAmgAddress, thermal_next_chunk,
          thermal_staging + 8U * thermal_next_chunk,
          AMG88xx_PIXEL_ARRAY_SIZE - 8U * thermal_next_chunk);
  now = millis();
  if (!thermal_consent.allowed()) {
    revoke_thermal_scan();
    return;
  }
  if (!chunk_ok || now - thermal_started_ms >= kThermalScanMaxMs) {
    thermal_scan_active = false;
    thermal_valid = false;
    amg_started = false;
    amg_stabilized = false;
    amg_ready_ms = 0;
    return;
  }
  if (++thermal_next_chunk == AMG88xx_PIXEL_ARRAY_SIZE / 8U) {
    for (unsigned i = 0; i < AMG88xx_PIXEL_ARRAY_SIZE; ++i)
      thermal[i] = thermal_staging[i];
    // The first chunk is older than the final chunk. Age the entire tuple
    // from the scan start, not the final transfer; this is not exposure time.
    thermal_sample_ms = thermal_started_ms;
    thermal_valid = true;
    sensor_recovery.record_success(desk_robot_room::SensorRecoverySchedule::kAmg);
    thermal_scan_active = false;
  }
}
void thermal_observation(uint32_t now) {
  // Never read I2C in the report path or stamp cached pixels with now.
  const bool valid = ROOM_AMG_FITTED && thermal_consent.allowed() &&
      thermal_valid && now - thermal_sample_ms <= kThermalStaleMs;
  // Retire expired grids until a complete new scan, even across clock rollover.
  thermal_valid = valid;
  telemetry.print(F("\"amg8833\":{\"valid\":")); jsbool(valid);
  if (valid) {
    telemetry.print(F(",\"sample_ms\":")); telemetry.print(thermal_sample_ms);
    telemetry.print(F(",\"pixels_c\":["));
    for (unsigned i = 0; i < AMG88xx_PIXEL_ARRAY_SIZE; ++i) {
      if (i) telemetry.print(',');
      number(thermal[i], 2);
    }
    telemetry.print(']');
  }
  telemetry.print('}');
}
// Retry only one missing I2C peripheral in each main-loop pass. Each
// attempt uses an independent bounded backoff, including millis() rollover.
// Wait phases are split across passes. The pinned Wire core still has
// synchronous hardware event waits without an I2C transaction timeout.
bool read_bme_variant(uint8_t address, uint8_t* variant_out) {
  // BME688 datasheet register 0xF0 (variant_id): 0x01 for BME688, 0x00 for BME680.
  Wire.beginTransmission(address);
  Wire.write(0xF0U);
  if (Wire.endTransmission(false) != 0) return false;
  if (Wire.requestFrom(address, static_cast<uint8_t>(1U)) != 1) return false;
  const int value = Wire.read();
  if (value < 0) return false;
  *variant_out = static_cast<uint8_t>(value);
  return true;
}
bool begin_bme() {
  // Retire the previous generation even if probing/configuration fails.
  bme_pending = false;
  bme_last_start_ms = 0;
  bme_address = 0;
  bme_variant_id = 0;
  bme_variant_known = false;
  bme_completed.invalidate();
  uint8_t chosen = 0;
  if (bme.begin(kBmePrimary)) {
    chosen = kBmePrimary;
  } else if (bme.begin(kBmeAlternate)) {
    chosen = kBmeAlternate;
  } else {
    return false;
  }
  bme_address = chosen;
  uint8_t variant = 0;
  if (!read_bme_variant(chosen, &variant)) {
    return false;
  }
  bme_variant_id = variant;
  bme_variant_known = true;
  if (variant != 0x01U) {
    // Do not qualify BME680 (0x00) or unknown variant as BME688; keep siblings running.
    return false;
  }
  // The pinned driver's setters return I2C configuration status. A
  // responding chip is not evidence that the requested profile was applied.
  return bme.setTemperatureOversampling(BME680_OS_8X) &&
      bme.setHumidityOversampling(BME680_OS_2X) &&
      bme.setPressureOversampling(BME680_OS_4X) &&
      bme.setIIRFilterSize(BME680_FILTER_SIZE_3) &&
      bme.setODR(BME68X_ODR_NONE) && bme.setGasHeater(320, 150);
}
void recover_sensors(uint32_t now) {
  // Sensirion requires 500 ms after stopPeriodicMeasurement before start.
  // Split the two I2C commands across loop passes instead of delay(500).
  if (scd_stop_pending && desk_robot_room::scd_stop_settled(now, scd_stop_ms)) {
    scd_stop_pending = false;
    // Read ASC mode while idle without issuing routine EEPROM writes.
    uint16_t asc_raw = 0;
    if (scd.getAutomaticSelfCalibrationEnabled(asc_raw) == 0 && asc_raw <= 1U) {
      scd_asc_known = true;
      scd_asc_enabled = asc_raw == 1U;
    } else {
      scd_asc_known = false;
      scd_asc_enabled = false;
    }
    scd_started = scd.startPeriodicMeasurement() == 0;
    scd_started_ms = millis();
    return;
  }
  if (ROOM_AMG_FITTED && thermal_consent.allowed()) {
    const bool amg_transaction = amg_recovery.step(Wire, now);
    if (amg_recovery.take_ready()) {
      amg_started = true;
      amg_stabilized = false;
      amg_ready_ms = now;
    }
    if (amg_transaction) return;
  }
  // Exclude a disabled or unconsented optional peripheral from retry scheduling.
  const bool amg_excluded = !ROOM_AMG_FITTED || !thermal_consent.allowed();
  const bool active[] = {scd_started || scd_stop_pending, bme_started,
                         amg_excluded || amg_started || amg_recovery.active()};
  const int sensor = sensor_recovery.next(now, active);
  if (sensor == desk_robot_room::SensorRecoverySchedule::kScd) {
    scd_valid = false;
    scd_asc_known = false;
    scd_asc_enabled = false;
    last_scd_ms = 0;
    scd.begin(Wire, SCD41_I2C_ADDR_62);
    // The pinned Sensirion stopPeriodicMeasurement() internally delay(500).
    // Send that same documented command as one I2C transaction;
    // start only after 500 ms in a different main-loop pass.
    if (desk_robot_room::scd_request_stop(Wire, SCD41_I2C_ADDR_62)) {
      // The required settle interval starts after the successful transfer.
      scd_stop_ms = millis();
      scd_stop_pending = true;
    }
  } else if (sensor == desk_robot_room::SensorRecoverySchedule::kBme) {
    bme_started = begin_bme();
    if (!bme_started) bme_completed.invalidate();
  } else if (!amg_excluded && sensor == desk_robot_room::SensorRecoverySchedule::kAmg) {
    thermal_scan_active = false;
    thermal_valid = false;
    amg_started = false;
    amg_stabilized = false;
    amg_ready_ms = 0;
    amg_recovery.begin();
    thermal_ever_requested = false;
  }
}
void report(uint32_t now) {
  // One bounded, newline-delimited source-of-observation frame each second.
  // Mac owns reconnect epochs, replay rejection, user consent and five pet
  // interpretation. The board does NOT speak, move, recognize or charge.
  // Formatting uses only already completed sensor acquisitions.
  telemetry.reset();
  telemetry.print(F("{\"v\":1,\"station\":\"room-pod-01\",\"seq\":"));
  telemetry.print(++sequence);
  telemetry.print(F(",\"at_ms\":")); telemetry.print(now);
  telemetry.print(F(",\"readings\":{"));
  scd_observation(now); telemetry.print(',');
  bme_observation(now); telemetry.print(',');
  radar_observation(now); telemetry.print(',');
  soil_observation(now); telemetry.print(',');
  thermal_observation(now);
  telemetry.println(F("}}"));
  // No queue growth or sensor-loop wait when the laptop is not reading.
  usb_tx.queue_report(telemetry, thermal_valid, thermal_consent.generation());
}
}  // namespace

void setup() {
  room_watchdog_ready = room_watchdog.begin(*NRF_WDT);
  if (!room_watchdog_ready) return;
  Serial.begin(115200);
  Wire.begin();
  Wire.setClock(100000);
  // Optional LD2410C streams on Serial1 at ROOM_RADAR_BAUD (115200 8N1 default);
  // missing hardware stays non-blocking so the shared climate/thermal station boots independently.
  Serial1.begin(ROOM_RADAR_BAUD);  // LD2410C, different UART from USB CDC Serial
#if ROOM_SOIL_FITTED
  analogReadResolution(12);
#endif
}
void loop() {
  if (!room_watchdog_ready) return;
  // Bounded read-only causal handshake, never a command to actuate.
  // Queue the response ahead of any subsequently generated JSON report.
  // Read at most 32 bytes each pass so live radar UART remains serviced.
  for (uint8_t count = 0; count < 32 && Serial.available() > 0; ++count) {
    const int value = Serial.read();
    if (value < 0) break;
    const uint8_t ch = static_cast<uint8_t>(value);
    if (usb_epoch_sync.consume(ch)) {
      usb_tx.queue_ack(usb_epoch_sync.token());
    }
    if (thermal_consent.consume(ch) && thermal_consent.take_revoked()) {
      revoke_thermal_scan();
      usb_tx.retire_thermal_report();
    }
  }
  uint32_t now = millis();
  // Only a complete protocol-validated *data* packet can renew acquisition.
  if (radar_uart.poll(now)) {
    radar_completed = radar_uart.completed_sample();
    radar_sample_clock.observe(true, true, radar_uart.completed_sample_ms());
  } else if (radar_uart.take_service_gap()) {
    radar_sample_clock.invalidate();
  }
  recover_sensors(now);
  now = millis();
  bme_step(now); // no heater-time sleep; preserve ROOM_RADAR_BAUD radar service
  now = millis();
  thermal_step(now); // one I2C chunk per loop, complete frame only
  // A completed scan can advance sample_ms during the transfer. Refresh
  // the report clock so its timestamp never predates that acquisition.
  now = millis();
  if (now - last_report_ms >= kReportMs) {
    last_report_ms = now;
    // Acquire periodic sensors even when an older USB line is in flight.
    scd_step(now);
    soil_step();
    now = millis();
    report(now);
  }
  usb_tx.step(usb_port, thermal_consent.allowed(), thermal_consent.generation()); // one FIFO-space-limited chunk; never wait for a reader
  room_watchdog.completed_pass(*NRF_WDT);
}
