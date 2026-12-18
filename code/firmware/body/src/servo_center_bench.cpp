// BENCH ONLY: one-shot centering of hornless MG90S units through USB0.
// The 400 ms window is a nominal POLLED deadline (not a hard real-time ISR/RMT
// cutoff). Keep all motors disconnected, both horns removed, use a separately
// current-limited regulated servo supply, and remove servo power manually if any
// receipt is missing, late, or uncertain. This is not physical travel qualification.
#include <Arduino.h>

#include "BodyPins.h"
#include "ServoPulse.h"
#include "ReplyTxQueue.h"
#include "ServoCenterBenchGate.h"

#if !DESK_ROBOT_STEPPER
#error Servo bench must neutralize the entire eight-phase actuator harness
#else
static_assert(body_pins::kMotorPinsCoverDcHarness,
              "Servo bench must hold both motor harness alternatives low");
#endif

namespace {
desk_robot::ServoCenterBenchGate gate;
desk_robot::ReplyTxQueue<256> replies;
bool pwm_ready = false;

unsigned center_duty() {
  return body_pins::servo_duty_for_degrees(
      90, body_pins::kServoMinUs, body_pins::kServoMaxUs);
}

int servo_pin(desk_robot::ServoCenterBenchGate::Channel ch) {
  return ch == desk_robot::ServoCenterBenchGate::Channel::Lift ?
      body_pins::kLiftServo : body_pins::kGripServo;
}

int servo_channel(desk_robot::ServoCenterBenchGate::Channel ch) {
  return ch == desk_robot::ServoCenterBenchGate::Channel::Lift ?
      body_pins::kServoChannels[0] : body_pins::kServoChannels[1];
}

void process_byte(int byte, std::uint32_t now_ms) {
  using Result = desk_robot::ServoCenterBenchGate::InputResult;
  const auto result = gate.feed(byte, now_ms, pwm_ready);
  if (result == Result::Rejected) {
    replies.enqueue_line("ERR CENTER invalid_busy_or_already_used");
  } else if (result == Result::Started) {
    const auto channel = gate.active();
    // Program the 1500 us commanded position BEFORE attaching PWM.
    ledcWrite(servo_channel(channel), center_duty());
    ledcAttachPin(servo_pin(channel), servo_channel(channel));
    replies.enqueue_line(channel == desk_robot::ServoCenterBenchGate::Channel::Lift ?
                         "OK CENTER LIFT started_400ms" :
                         "OK CENTER GRIP started_400ms");
  }
}

void service_deadline() {
  const std::uint32_t now_ms = millis();
  if (!gate.should_detach(now_ms)) return;
  const int pin = servo_pin(gate.active());
  digitalWrite(pin, LOW);
  ledcDetachPin(pin);
  pinMode(pin, OUTPUT);
  gate.complete(now_ms);
  replies.enqueue_line("OK CENTER_DONE pwm_detached");
}
}  // namespace

void setup() {
  // Drive both harness alternatives LOW as a precaution. Motor disconnection is mandatory.
  for (const int pin : body_pins::kMotorPins) {
    digitalWrite(pin, LOW);
    pinMode(pin, OUTPUT);
  }
  for (const int pin : body_pins::kServoPins) {
    digitalWrite(pin, LOW);
    pinMode(pin, OUTPUT);
  }
  Serial.begin(115200);
  // Servo channels own isolated 50 Hz timer 2, exactly as the full body.
  pwm_ready = ledcSetup(body_pins::kServoChannels[0],
                        body_pins::kServoFrequency,
                        body_pins::kServoResolution) != 0;
  pwm_ready = ledcSetup(body_pins::kServoChannels[1],
                        body_pins::kServoFrequency,
                        body_pins::kServoResolution) != 0 && pwm_ready;
  replies.enqueue_line("INFO BENCH ONLY: motors disconnected, both horns removed");
  replies.enqueue_line("INFO nominal 400ms polled detach; power off manually on uncertain receipt");
  replies.enqueue_line("INFO USB commands CENTER LIFT or CENTER GRIP, once each");
  if (!pwm_ready) replies.enqueue_line("ERR LEDC setup_no_servo_output");
}

void loop() {
  service_deadline();
  // A continuous 115200-baud input stream cannot keep this loop busy
  // indefinitely and postpone the next servo PWM detachment deadline.
  const int available = Serial.available();
  const std::size_t budget = gate.serial_budget(
      available > 0 ? static_cast<std::size_t>(available) : 0U);
  for (std::size_t scanned = 0; scanned < budget; ++scanned) {
    service_deadline();
    const int byte = Serial.read();
    if (byte < 0) break;
    process_byte(byte, millis());
  }
  // A saturated or disconnected USB TX must never extend an active pulse.
  // Replies may be dropped; loss of a receipt is not permission to retry.
  service_deadline();
  replies.drain(Serial);
}
