#include <initializer_list>
#include "BodyControl.h"

#include <cstdint>
#include <stdexcept>
#include <string>

namespace {
#define check(condition)                                                     \
  do {                                                                       \
    if (!(condition))                                                        \
      throw std::runtime_error(                                              \
          "pose read-only contract failed at line " +                        \
          std::to_string(__LINE__));                                         \
  } while (false)

std::string request(desk_robot::BodyControl& body,
                    desk_robot::LineReceiver& receiver,
                    const std::string& line, std::uint32_t now_ms,
                    std::uint64_t sample_us) {
  char reply[desk_robot::kReplyCapacity]{};
  bool complete = false;
  for (char byte : line)
    if (receiver.feed(byte, now_ms, body, reply, sizeof(reply), sample_us))
      complete = true;
  check(complete);
  return reply;
}

void verify() {
  desk_robot::BodyControl body;
  desk_robot::LineReceiver head;
  check(request(body, head, "pose\r\n", 10, 100000) ==
        "ERR pose clock_or_sequence_unavailable");
  body.set_boot_epoch(42);
  const std::string expected =
      "{\"v\":2,\"body_boot\":42,\"origin\":0,\"seq\":1,"
      "\"sample_us\":100001,\"x_mm\":0,\"y_mm\":0,"
      "\"yaw_mrad\":0,\"quality\":\"unavailable\",\"heading_quality\":\"unavailable\",\"xy_quality\":\"unavailable\"}";
  const auto first = request(body, head, "pose\r\n", 10, 100001);
  check(first == expected);
  check(first.size() < desk_robot::kReplyCapacity);
  check(!body.state().armed && body.state().left == 0 && body.state().right == 0);
  check(request(body, head, "pose\r\n", 10, 100001) ==
        "ERR pose clock_or_sequence_unavailable");
  check(request(body, head, "pose\r\n", 11, 100000) ==
        "ERR pose clock_or_sequence_unavailable");
  check(request(body, head, "pose extra\r\n", 11, 100002) ==
        "ERR pose bad_arguments");
  check(request(body, head, "pose v=2\r\n", 11, 100002) ==
        "ERR pose bad_arguments");
  check(request(body, head, "pose\r\n", 11, 100002).find("\"seq\":2") !=
        std::string::npos);
  check(request(body, head, "arm\r\n", 12, 100003) == "OK arm");
  check(request(body, head, "drive 20 20 250\r\n", 13, 100004).find("OK drive") == 0);
  const auto left = body.state().left;
  const auto right = body.state().right;
  check(request(body, head, "pose\r\n", 14, 100005).find(
      "\"quality\":\"unavailable\"") != std::string::npos);
  check(body.state().armed && body.state().left == left &&
        body.state().right == right);
  // A pose request must NOT refresh the 500 ms remote control watchdog.
  check(request(body, head, "pose\r\n", 514, 600005).find(
      "\"quality\":\"unavailable\"") != std::string::npos);
  check(!body.state().armed && body.state().left == 0 &&
        body.state().right == 0);
  check(request(body, head, "stop\r\n", 515, 600006) == "OK stop");
  body.set_boot_epoch(99);
  const auto reboot = request(body, head, "pose\r\n", 1, 8);
  check(reboot.find("\"body_boot\":99") != std::string::npos);
  check(reboot.find("\"seq\":1") != std::string::npos);
  check(reboot.find("\"sample_us\":8") != std::string::npos);
  // Invalid times never become a recent body observation.
  check(request(body, head, "pose\r\n", 2, 9007199254740992ULL) ==
        "ERR pose clock_or_sequence_unavailable");
  // Reassigning the SAME boot identity cannot reset its sequence fence.
  body.set_boot_epoch(99);
  check(request(body, head, "pose\r\n", 3, 9).find("\"seq\":2") !=
        std::string::npos);

}

// Heavy read-only polling and rejected UART input must not turn into either a
// remote-control keepalive or an apparent new measured wheel observation.
void verify_poll_flood_and_malformed_frames() {
  desk_robot::BodyControl body;
  desk_robot::LineReceiver receiver;
  body.set_boot_epoch(73);
  check(request(body, receiver, "arm\r\n", 10, 0) == "OK arm");
  check(request(body, receiver, "drive 15 -15 250\r\n", 11, 0)
            .find("OK drive") == 0);

  std::uint32_t sequence = 0;
  for (std::uint32_t now = 12; now <= 612; now += 24) {
    const auto response = request(
        body, receiver, "pose\r\n", now,
        static_cast<std::uint64_t>(now) * 1000ULL);
    check(response.find("\"seq\":" + std::to_string(++sequence) + ",") !=
          std::string::npos);
    check(response.find("\"origin\":0") != std::string::npos);
    check(response.find("\"quality\":\"unavailable\"") != std::string::npos);
    if (now >= 276)
      check(body.state().left == 0 && body.state().right == 0);
    if (now >= 516) check(!body.state().armed);
  }
  check(!body.state().armed);
  check(request(body, receiver, "pose v=2\r\n", 650, 650000) ==
        "ERR pose bad_arguments");
  check(request(body, receiver, "pose\rjunk\n", 650, 650000) ==
        "ERR input invalid_ascii");
  check(request(body, receiver,
                "pose" + std::string(desk_robot::kMaxLineLength + 1, 'x') +
                    "\r\n", 650, 650000) ==
        "ERR input line_too_long");
  const auto next = request(body, receiver, "pose\r\n", 650, 650000);
  check(next.find("\"seq\":" + std::to_string(sequence + 1) + ",") !=
        std::string::npos);
  check(next.find("\"quality\":\"unavailable\"") != std::string::npos);
  check(!body.state().armed && body.state().left == 0 &&
        body.state().right == 0);
}
// A failed reply serialization must not invent a missing sample in the
// downstream sequence, even if a future caller uses a smaller UART buffer.
void verify_pose_capacity_failure_preserves_clock_and_sequence() {
  desk_robot::BodyControl body;
  desk_robot::LineReceiver receiver;
  body.set_boot_epoch(88);
  char small[48]{};
  body.execute("pose", 4, 1, small, sizeof(small), false, 111111);
  check(std::string(small) == "ERR pose reply_capacity");
  const auto first = request(body, receiver, "pose\r\n", 1, 111111);
  check(first.find("\"seq\":1,") != std::string::npos);
  check(first.find("\"sample_us\":111111,") != std::string::npos);

  // C99 snprintf permits capacity zero without writing to the destination.
  // A failed zero-size response must not update sample provenance either.
  char no_space[1] = {'X'};
  body.execute("pose", 4, 2, no_space, 0, false, 111112);
  check(no_space[0] == 'X');
  const auto next = request(body, receiver, "pose\r\n", 2, 111112);
  check(next.find("\"seq\":2,") != std::string::npos);
  check(next.find("\"sample_us\":111112,") != std::string::npos);
  check(!body.state().armed && body.state().left == 0 &&
        body.state().right == 0);
}
void verify_wheel_capture_stays_read_only() {
  desk_robot::BodyControl body;
  desk_robot::LineReceiver receiver;
  check(!body.configure_wheel_angle_capture(4000, 4000, 200, 80));
  body.set_boot_epoch(101);
  check(!body.configure_wheel_angle_capture(4000, 12000, 200, 80));
  check(body.configure_wheel_angle_capture(4000, 4000, 200, 80));
  check(!body.configure_wheel_angle_capture(4000, 4000, 200, 80));
  desk_robot::AccessoryReadings readings{};
  auto update = [](desk_robot::AngleRaw& a, std::uint16_t value,
                   std::uint32_t sequence, std::uint32_t at_ms) {
    a.present = a.valid = true;
    a.magnet_status = 0x20;
    a.angle = value;
    a.sample_seq = sequence;
    a.at_ms = at_ms;
  };
  update(readings.angle[1], 4000, 1, 100);
  update(readings.angle[2], 20, 1, 100);
  body.set_accessories(readings, 100);
  check(body.wheel_angle_capture(false).continuous() &&
        body.wheel_angle_capture(true).continuous());
  update(readings.angle[1], 12, 2, 150);
  update(readings.angle[2], 4080, 2, 150);
  body.set_accessories(readings, 150);
  check(body.wheel_angle_capture(false).angular_counts() == 108 &&
        body.wheel_angle_capture(true).angular_counts() == -36);
  body.set_accessories(readings, 160); // cached values are duplicates
  check(body.wheel_angle_capture(false).angular_counts() == 108);
  readings.angle[1].magnet_status = 0; // broken magnet cannot keep old ticks
  update(readings.angle[2], 4070, 3, 180);
  body.set_accessories(readings, 180);
  check(!body.wheel_angle_capture(false).continuous() &&
        body.wheel_angle_capture(true).angular_counts() == -46);
  update(readings.angle[1], 20, 4, 190);
  body.set_accessories(readings, 190); // new baseline, no bridged travel
  check(body.wheel_angle_capture(false).continuous() &&
        body.wheel_angle_capture(false).angular_counts() == 0);
  update(readings.angle[1], 12, 2, 150); // old acquisition replay
  body.set_accessories(readings, 195);
  check(!body.wheel_angle_capture(false).continuous());
  // No raw shaft reading may promote the UART pose, renew a watchdog or ARM.
  check(request(body, receiver, "pose\r\n", 196, 196000).find(
      "\"quality\":\"unavailable\"") != std::string::npos);
  check(!body.state().armed && body.state().left == 0 &&
        body.state().right == 0);
  body.set_boot_epoch(102); // no prior shaft origin survives a reboot
  check(!body.wheel_angle_capture(false).continuous() &&
        !body.wheel_angle_capture(true).continuous());
  check(!body.configure_wheel_angle_capture(0, 4000, 200, 80));
  check(body.configure_wheel_angle_capture(4000, 4000, 200, 80));
}
void verify_wheel_epoch_recovery() {
  for (std::uint32_t gap : {0x7fffffffU, 0x80000000U, 0x80000001U}) {
    desk_robot::BodyControl body;
    body.set_boot_epoch(101);
    check(body.configure_wheel_angle_capture(4000, 4000, 100, 60));
    check(body.configure_wheel_pair_skew(10));
    desk_robot::AccessoryReadings reads{};
    const auto sample = [&](std::uint32_t seq, std::uint32_t at,
                            std::uint16_t value) {
      for (unsigned side : {1U, 2U}) {
        auto& a = reads.angle[side];
        a.present = a.valid = true;
        a.magnet_status = 0x20;
        a.angle = value;
        a.sample_seq = seq;
        a.at_ms = at;
      }
      body.set_accessories(reads, at);
    };
    constexpr std::uint32_t start = 0xfffffff0U;
    sample(0xfffffffeU, start - 10U, 100);
    sample(0xffffffffU, start, 105);
    const auto first = body.wheel_pair_receipt();
    check(first.valid && first.left_delta == 5 && first.right_delta == 5);
    reads.angle[1].valid = false;  // NACK leaves the source sequence intact.
    body.set_accessories(reads, start + 1U);
    check(!body.wheel_pair_receipt().valid);
    const auto after = start + gap;
    if (gap >= 0x80000000U) {
      sample(1U, after, 200);
      check(!body.wheel_angle_capture(false).continuous() &&
            !body.wheel_angle_capture(true).continuous());
      check(body.advance_wheel_acquisition_epoch(2U));
      check(!body.advance_wheel_acquisition_epoch(1U));
      sample(0xffffffffU, after, 105);
      check(!body.wheel_angle_capture(false).continuous() &&
            !body.wheel_angle_capture(true).continuous());
    }
    sample(1U, after, 200);
    check(!body.wheel_pair_receipt().valid);
    for (bool right : {false, true}) {
      const auto& wheel = body.wheel_angle_capture(right);
      check(wheel.continuous() && wheel.angular_counts() == 0);
    }
    sample(2U, after + 10U, 201);
    const auto& next = body.wheel_pair_receipt();
    check(next.valid && next.segment == first.segment + 1U &&
          next.pair_seq == first.pair_seq + 1U);
    check(next.left_delta == 1 && next.right_delta == 1);
    check(body.wheel_pose_state().origin == 0 && !body.state().armed &&
          body.state().left == 0 && body.state().right == 0);
  }
}
void verify_angle_qualification_telemetry() {
  desk_robot::BodyControl body;
  desk_robot::LineReceiver receiver;
  body.set_boot_epoch(123);
  desk_robot::AccessoryReadings readings{};
  auto& nose = readings.angle[0];
  auto& left = readings.angle[1];
  auto& right = readings.angle[2];
  nose.present = nose.valid = true;
  nose.magnet_status = 0x20;
  nose.angle = 100;
  nose.sample_seq = 1;
  nose.at_ms = 970;
  left.present = left.valid = true;
  left.magnet_status = 0x20;
  left.angle = 4094;
  left.sample_seq = 7;
  left.at_ms = 980;
  right.present = right.valid = true;
  right.magnet_status = 0x20;
  right.angle = 12;
  right.sample_seq = 9;
  right.at_ms = 990;
  body.set_accessories(readings, 1000);
  auto reply = request(body, receiver, "aux\r\n", 1000, 0);
  check(reply.find("\"seq\":[1,7,9]") != std::string::npos);
  check(reply.find("\"age_ms\":[30,20,10]") != std::string::npos);
  check(reply.find("\"boot_id\":123,\"wheel_travel_qualified\":false") != std::string::npos);
  check(reply.find("\"valid_mask\":7") != std::string::npos);
  check(reply.size() < desk_robot::kReplyCapacity);
  check(!body.state().armed);
  // Cached conversions age; AUX reads cannot change the AS5600 identity.
  reply = request(body, receiver, "aux\r\n", 1100, 0);
  check(reply.find("\"seq\":[1,7,9]") != std::string::npos);
  check(reply.find("\"age_ms\":[130,120,110]") != std::string::npos);
  left.valid = false; // A failed magnet or mux must not look valid.
  body.set_accessories(readings, 1120);
  reply = request(body, receiver, "aux\r\n", 1120, 0);
  check(reply.find("\"valid_mask\":5") != std::string::npos);
  check(reply.find("\"seq\":[1,7,9]") != std::string::npos);
  // At timestamp zero after millis rollover, nonzero source sequence
  // differentiates a real conversion from an uninitialized sample.
  body.set_boot_epoch(124);
  nose.at_ms = 0;
  nose.sample_seq = 2;
  nose.valid = true;
  right.at_ms = 0xfffffff0U;
  right.sample_seq = 10;
  right.valid = true;
  left.sample_seq = 0;
  body.set_accessories(readings, 20);
  reply = request(body, receiver, "aux\r\n", 20, 0);
  check(reply.find("\"seq\":[2,0,10]") != std::string::npos);
  check(reply.find("\"age_ms\":[20,0,36]") != std::string::npos);
  check(reply.find("\"boot_id\":124,\"wheel_travel_qualified\":false") != std::string::npos);
  check(!body.state().armed && body.state().left == 0 && body.state().right == 0);
}
void verify_paired_wheel_acquisitions() {
  desk_robot::BodyControl body;
  desk_robot::LineReceiver receiver;
  check(!body.configure_wheel_pair_skew(25));
  body.set_boot_epoch(201);
  check(body.configure_wheel_angle_capture(4000, 4000, 200, 150));
  check(!body.configure_wheel_pair_skew(0));
  check(!body.configure_wheel_pair_skew(101));
  check(body.configure_wheel_pair_skew(25));
  check(!body.configure_wheel_pair_skew(25));
  desk_robot::AccessoryReadings reads{};
  auto update = [](desk_robot::AngleRaw& a, std::uint16_t angle,
                   std::uint32_t seq, std::uint32_t ms) {
    a.present = a.valid = true;
    a.magnet_status = 0x20;
    a.angle = angle; a.sample_seq = seq; a.at_ms = ms;
  };
  update(reads.angle[1], 4000, 1, 100);
  update(reads.angle[2], 20, 1, 112);
  body.set_accessories(reads, 112);
  check(!body.wheel_pair_receipt().valid);
  update(reads.angle[1], 4010, 2, 200);
  body.set_accessories(reads, 200);
  check(!body.wheel_pair_receipt().valid);
  update(reads.angle[2], 10, 2, 212);
  body.set_accessories(reads, 212);
  const auto first = body.wheel_pair_receipt();
  check(first.valid && first.pair_seq == 1 && first.segment == 1);
  check(first.left_delta == 10 && first.right_delta == -10);
  check(first.left_seq == 2 && first.right_seq == 2);
  check(first.skew_ms == 12 && first.left_ms == 200 && first.right_ms == 212);
  body.set_accessories(reads, 213); // same read cannot advance pair sequence
  check(body.wheel_pair_receipt().pair_seq == 1);
  update(reads.angle[1], 4020, 3, 300);
  body.set_accessories(reads, 300);
  check(body.wheel_pair_receipt().valid); // latest confirmed pair is unchanged
  body.set_accessories(reads, 326); // unmatched one-leg sample times out
  check(!body.wheel_pair_receipt().valid);
  check(!body.wheel_angle_capture(false).continuous());
  check(!body.wheel_angle_capture(true).continuous());
  update(reads.angle[1], 4030, 4, 340);
  update(reads.angle[2], 5, 3, 352);
  body.set_accessories(reads, 352); // new local segment
  update(reads.angle[1], 4040, 5, 410);
  body.set_accessories(reads, 410);
  update(reads.angle[2], 4090, 4, 422);
  body.set_accessories(reads, 422);
  check(body.wheel_pair_receipt().valid &&
        body.wheel_pair_receipt().pair_seq == 2 &&
        body.wheel_pair_receipt().segment == 2);
  reads.angle[1].magnet_status = 0; // fault on any wheel revokes pair
  body.set_accessories(reads, 425);
  check(!body.wheel_pair_receipt().valid);
  check(request(body, receiver, "pose\r\n", 425, 425000).find(
      "\"quality\":\"unavailable\"") != std::string::npos);
  check(!body.state().armed && body.state().left == 0 &&
        body.state().right == 0);
  body.set_boot_epoch(202);
  check(!body.wheel_pair_receipt().valid);
  check(!body.configure_wheel_pair_skew(20));
  check(body.configure_wheel_angle_capture(4000, 4000, 200, 150));
  check(body.configure_wheel_pair_skew(25));
  // The first pair after a new boot cannot reuse old body sequence/segment.
  update(reads.angle[1], 4090, 1, 0xfffffff0U);
  update(reads.angle[2], 10, 1, 0);
  body.set_accessories(reads, 0);
  update(reads.angle[1], 4093, 2, 0x20U);
  body.set_accessories(reads, 0x20U);
  update(reads.angle[2], 8, 2, 0x30U);
  body.set_accessories(reads, 0x30U);
  check(body.wheel_pair_receipt().valid &&
        body.wheel_pair_receipt().pair_seq == 1 &&
        body.wheel_pair_receipt().left_delta == 3 &&
        body.wheel_pair_receipt().right_delta == -2 &&
        body.wheel_pair_receipt().skew_ms == 16);
  check(!body.state().armed);
}
void verify_imu_yaw_never_promotes_pose() {
  desk_robot::BodyControl body;
  desk_robot::LineReceiver receiver;
  auto limits = desk_robot::ImuYawCapture::Calibration{};
  limits.axis = 2;
  limits.sign = 1;
  limits.max_rate_raw = 500;
  limits.bias_uncertainty_raw = 20;
  limits.scale_error_ppm = 20000;
  limits.accel_norm_min_raw = 12000;
  limits.accel_norm_max_raw = 20000;
  limits.temp_min_raw = -1000;
  limits.temp_max_raw = 1000;
  limits.max_gap_ms = 200;
  limits.max_age_ms = 150;
  limits.max_yaw_error_urad = 500000;
  check(!body.configure_imu_yaw_capture(limits));
  body.set_boot_epoch(302);
  check(!body.configure_imu_yaw_capture(limits)); // unrecognized IMU
  body.set_imu_identity(4, 0x68, 0);
  check(body.configure_imu_yaw_capture(limits));
  check(!body.configure_imu_yaw_capture(limits));
  desk_robot::BerryReading r{};
  r.model = desk_robot::BerryModel::Mpu6050;
  r.valid = r.low_g_status_valid = true;
  r.accel[2] = 16384;
  r.gyro[2] = 131;
  r.temperature_raw = 100;
  r.at_ms = 100;
  body.set_imu(r);
  check(body.imu_yaw_capture().continuous());
  r.at_ms = 200;
  body.set_imu(r);
  check(body.imu_yaw_capture().yaw_urad() == 1745);
  check(body.imu_yaw_capture().fresh(200));
  check(!body.imu_yaw_capture().fresh(400));
  check(request(body, receiver, "pose\r\n", 210, 210000).find(
      "\"quality\":\"unavailable\"") != std::string::npos);
  r.at_ms = 300;
  r.low_g_irq = true;
  body.set_imu(r);
  check(!body.imu_yaw_capture().continuous()); // pickup/low-g breaks origin
  check(!body.state().armed);
  body.set_boot_epoch(303);
  check(!body.imu_yaw_capture().continuous());
  check(!body.configure_wheel_pair_skew(25));
  check(body.configure_imu_yaw_capture(limits)); // explicitly new boot-only cal
  check(request(body, receiver, "pose\r\n", 2, 100).find(
      "\"quality\":\"unavailable\"") != std::string::npos);
}
void verify_qualified_pose_is_never_implicit_navigation() {
  desk_robot::BodyControl body;
  desk_robot::LineReceiver receiver;
  body.set_boot_epoch(502);
  body.set_imu_identity(4, 0x68, 0);
  desk_robot::ImuYawCapture::Calibration yaw{};
  yaw.axis = 2; yaw.sign = 1;
  yaw.max_rate_raw = 500; yaw.bias_uncertainty_raw = 20;
  yaw.scale_error_ppm = 20000;
  yaw.accel_norm_min_raw = 12000; yaw.accel_norm_max_raw = 20000;
  yaw.temp_min_raw = -1000; yaw.temp_max_raw = 1000;
  yaw.max_gap_ms = 200; yaw.max_age_ms = 150;
  yaw.max_yaw_error_urad = 500000;
  check(body.configure_imu_yaw_capture(yaw));
  check(body.configure_wheel_angle_capture(4000, 4000, 200, 150));
  check(body.configure_wheel_pair_skew(25));
  desk_robot::WheelPoseIntegrator::Calibration geom{};
  geom.left_nm_per_count = geom.right_nm_per_count = 100000;
  geom.left_forward_sign = 1; geom.right_forward_sign = -1;
  geom.track_width_mm = 100; geom.max_pair_step_mm = 25;
  geom.max_pair_skew_ms = 25; geom.max_imu_skew_ms = 50;
  geom.max_age_ms = 200; geom.wheel_error_ppm = 10000;
  geom.imu_alignment_error_urad = 1000;
  geom.max_wheel_gyro_residual_urad = 50000;
  geom.max_xy_error_mm = 30; geom.max_yaw_error_urad = 500000;
  geom.stationary_gyro_step_urad = 500; geom.stationary_pairs_required = 3;
  check(body.configure_wheel_pose(geom));
  check(!body.start_local_pose_origin(100));
  desk_robot::BerryReading imu{};
  imu.model = desk_robot::BerryModel::Mpu6050;
  imu.valid = imu.low_g_status_valid = true;
  imu.accel[2] = 16384;
  imu.temperature_raw = 100;
  desk_robot::AccessoryReadings angles{};
  for (unsigned i = 1; i <= 2; ++i) {
    angles.angle[i].present = angles.angle[i].valid = true;
    angles.angle[i].magnet_status = 0x20;
    angles.angle[i].angle = 100;
  }
  // Pair baselines and three DISTINCT stationary paired conversions.
  for (std::uint32_t seq = 1; seq <= 4; ++seq) {
    const auto at = seq * 100U;
    imu.at_ms = at + 5;
    body.set_imu(imu);
    angles.angle[1].at_ms = at;
    angles.angle[2].at_ms = at + 10;
    angles.angle[1].sample_seq = seq;
    angles.angle[2].sample_seq = seq;
    body.set_accessories(angles, at + 10);
  }
  check(body.wheel_pose_state().origin == 0);
  // A previously stationary receipt is still readable during a new,
  // unmatched wheel acquisition, but cannot authorize a new origin.
  imu.at_ms = 415;
  body.set_imu(imu);
  angles.angle[1].at_ms = 415;
  angles.angle[1].sample_seq = 5;
  body.set_accessories(angles, 415);
  check(body.wheel_pair_receipt().valid);
  check(!body.start_local_pose_origin(415));
  check(body.wheel_pose_state().origin == 0);
  angles.angle[2].at_ms = 420;
  angles.angle[2].sample_seq = 5;
  body.set_accessories(angles, 420);
  // A fresh IMU conversion may contain motion since the paired evidence.
  imu.at_ms = 421;
  body.set_imu(imu);
  check(!body.start_local_pose_origin(421));
  check(body.wheel_pose_state().origin == 0);
  imu.at_ms = 435;
  body.set_imu(imu);
  angles.angle[1].at_ms = 430;
  angles.angle[2].at_ms = 440;
  angles.angle[1].sample_seq = angles.angle[2].sample_seq = 6;
  body.set_accessories(angles, 440);
  check(body.start_local_pose_origin(440));
  check(body.wheel_pose_state().origin == 1);
  imu.at_ms = 505;
  body.set_imu(imu);
  angles.angle[1].angle = 110;
  angles.angle[2].angle = 90;
  angles.angle[1].at_ms = 500;
  angles.angle[2].at_ms = 510;
  angles.angle[1].sample_seq = 7;
  angles.angle[2].sample_seq = 7;
  body.set_accessories(angles, 510);
  check(body.wheel_pose_state().x_mm == 1);
  check(body.wheel_pose_state().quality == desk_robot::WheelPoseIntegrator::Quality::Degraded);
  check(body.wheel_pose_state().heading_quality == desk_robot::WheelPoseIntegrator::Quality::Valid);
  check(body.wheel_pose_state().xy_quality == desk_robot::WheelPoseIntegrator::Quality::Unavailable);
  const auto pair_seq = body.wheel_pose_state().sample_seq;
  body.set_accessories(angles, 511); // cached angle and gyro cannot advance pose
  check(body.wheel_pose_state().sample_seq == pair_seq);
  // The v2 diagnostic exposes heading separately. Synthetic integration
  // cannot attest traction or supply navigation-authorized XY.
  const auto wire = request(body, receiver, "pose\r\n", 512, 512000);
  check(wire.find("\"quality\":\"unavailable\"") != std::string::npos);
  check(wire.find("\"heading_quality\":\"valid\"") != std::string::npos);
  check(wire.find("\"xy_quality\":\"unavailable\"") != std::string::npos);
  check(body.wheel_pair_receipt().valid);
  body.motor_watchdog_trip();
  check(body.wheel_pose_state().origin == 0 &&
        body.wheel_pose_state().quality ==
            desk_robot::WheelPoseIntegrator::Quality::Unavailable);
  check(!body.wheel_pair_receipt().valid &&
        !body.wheel_angle_capture(false).continuous() &&
        !body.wheel_angle_capture(true).continuous());
  check(!body.start_local_pose_origin(514));
  body.set_accessories(angles, 515); // a cached old packet cannot resurrect it
  check(!body.wheel_pair_receipt().valid &&
        body.wheel_pose_state().origin == 0);
  imu.low_g_irq = true;
  imu.at_ms = 600;
  body.set_imu(imu);
  check(body.wheel_pose_state().origin == 0);
  check(!body.start_local_pose_origin(601));
  body.set_boot_epoch(503);
  check(!body.wheel_pose_state().origin && !body.wheel_pose_state().sample_seq);
  check(!body.configure_wheel_pose(geom));
  check(!body.state().armed && body.state().left == 0 &&
        body.state().right == 0);
}

// Use the SAME safety time for every read: a normal tick may revoke an
// expired permit, but fresh telemetry must never renew it or consume ticks.
void verify_active_telemetry(desk_robot::BodyControl& body,
                             desk_robot::LineReceiver& receiver) {
  constexpr std::uint32_t now = 475;
  const auto permit = body.drive_remaining(now);
  const auto watchdog = body.watchdog_remaining(now);
  check(permit > 0 && watchdog > 0);
  const auto left = body.wheel_angle_capture(false);
  const auto right = body.wheel_angle_capture(true);
  const auto pair = body.wheel_pair_receipt();
  const auto pose = body.wheel_pose_state();
  const auto wire = request(body, receiver, "pose\r\n", now, 475000);
  check(wire.find("\"quality\":\"unavailable\"") != std::string::npos);
  for (int poll = 0; poll < 32; ++poll) {
    const auto aux = request(body, receiver, "aux\r\n", now, 0);
    check(aux.find("\"seq\":[0,6,6]") != std::string::npos);
    check(body.state().armed && body.state().left == 20 && body.state().right == 20);
    check(body.drive_remaining(now) == permit && body.watchdog_remaining(now) == watchdog);
    const auto& l = body.wheel_angle_capture(false);
    const auto& r = body.wheel_angle_capture(true);
    check(l.continuous() && r.continuous());
    check(l.angular_counts() == left.angular_counts() &&
          r.angular_counts() == right.angular_counts());
    check(l.last_delta() == left.last_delta() && r.last_delta() == right.last_delta());
    check(l.segment() == left.segment() && r.segment() == right.segment());
    const auto& current = body.wheel_pair_receipt();
    check(current.valid && current.pair_seq == pair.pair_seq &&
          current.segment == pair.segment && current.left_seq == pair.left_seq &&
          current.right_seq == pair.right_seq);
    const auto& p = body.wheel_pose_state();
    check(p.quality == pose.quality && p.origin == pose.origin &&
          p.sample_seq == pose.sample_seq && p.sample_ms == pose.sample_ms &&
          p.x_mm == pose.x_mm && p.y_mm == pose.y_mm && p.yaw_mrad == pose.yaw_mrad &&
          p.xy_error_mm == pose.xy_error_mm && p.yaw_error_mrad == pose.yaw_error_mrad);
  }
}

void verify_commanded_motion_requires_measured_travel(bool lose_encoder) {
  desk_robot::BodyControl body;
  desk_robot::LineReceiver receiver;
  body.set_boot_epoch(602);
  body.require_imu_for_motion(true);
  body.set_imu_identity(4, 0x68, 0);
  desk_robot::ImuYawCapture::Calibration yaw{};
  yaw.axis = 2; yaw.sign = 1;
  yaw.max_rate_raw = 500; yaw.bias_uncertainty_raw = 20;
  yaw.scale_error_ppm = 20000;
  yaw.accel_norm_min_raw = 12000; yaw.accel_norm_max_raw = 20000;
  yaw.temp_min_raw = -1000; yaw.temp_max_raw = 1000;
  yaw.max_gap_ms = 200; yaw.max_age_ms = 150;
  yaw.max_yaw_error_urad = 500000;
  check(body.configure_imu_yaw_capture(yaw));
  check(body.configure_wheel_angle_capture(4000, 4000, 200, 150));
  check(body.configure_wheel_pair_skew(25));
  desk_robot::WheelPoseIntegrator::Calibration geom{};
  geom.left_nm_per_count = geom.right_nm_per_count = 100000;
  geom.left_forward_sign = 1; geom.right_forward_sign = -1;
  geom.track_width_mm = 100; geom.max_pair_step_mm = 25;
  geom.max_pair_skew_ms = 25; geom.max_imu_skew_ms = 50;
  geom.max_age_ms = 200; geom.wheel_error_ppm = 10000;
  geom.imu_alignment_error_urad = 1000;
  geom.max_wheel_gyro_residual_urad = 50000;
  geom.max_xy_error_mm = 30; geom.max_yaw_error_urad = 500000;
  geom.stationary_gyro_step_urad = 500; geom.stationary_pairs_required = 3;
  check(body.configure_wheel_pose(geom));

  desk_robot::BerryReading imu{};
  imu.model = desk_robot::BerryModel::Mpu6050;
  imu.valid = imu.low_g_status_valid = true;
  imu.accel[2] = 16384;
  imu.temperature_raw = 100;
  desk_robot::AccessoryReadings angles{};
  for (unsigned i = 1; i <= 2; ++i) {
    angles.angle[i].present = angles.angle[i].valid = true;
    angles.angle[i].magnet_status = 0x20;
    angles.angle[i].angle = 100;
  }
  for (std::uint32_t seq = 1; seq <= 4; ++seq) {
    const auto at = seq * 100U;
    imu.at_ms = at + 5;
    body.set_imu(imu);
    angles.angle[1].at_ms = at;
    angles.angle[2].at_ms = at + 10;
    angles.angle[1].sample_seq = angles.angle[2].sample_seq = seq;
    body.set_accessories(angles, at + 10);
  }
  check(body.start_local_pose_origin(410));
  check(body.wheel_pose_state().origin == 1);
  // Active drive commands never synthesize wheel displacement when measured
  // wheel counts stay identical across fresh acquisitions.
  check(request(body, receiver, "arm\r\n", 420, 420000) == "OK arm");
  check(request(body, receiver, "drive 20 20 250\r\n", 430, 430000).find("OK drive") == 0);
  check(body.state().armed && body.state().left == 20 && body.state().right == 20);
  imu.at_ms = 455;
  body.set_imu(imu);
  angles.angle[1].at_ms = 450;
  angles.angle[2].at_ms = 460;
  angles.angle[1].sample_seq = angles.angle[2].sample_seq = 5;
  body.set_accessories(angles, 460);
  check(body.state().left == 20 && body.state().right == 20);
  check(body.wheel_pose_state().x_mm == 0 && body.wheel_pose_state().y_mm == 0);
  check(body.wheel_pose_state().quality == desk_robot::WheelPoseIntegrator::Quality::Valid);

  // The command is still forward, but the two measured wheels now move
  // backward. Signed travel must follow the encoders rather than PWM.
  const auto stationary_pair = body.wheel_pose_state().sample_seq;
  imu.at_ms = 470;
  body.set_imu(imu);
  angles.angle[1].at_ms = 465;
  angles.angle[2].at_ms = 475;
  angles.angle[1].sample_seq = angles.angle[2].sample_seq = 6;
  angles.angle[1].angle = 90;
  angles.angle[2].angle = 110;
  body.set_accessories(angles, 475);
  check(body.state().armed && body.state().left == 20 && body.state().right == 20);
  check(body.wheel_pose_state().sample_seq == stationary_pair + 1);
  check(body.wheel_pose_state().x_mm == -1 && body.wheel_pose_state().y_mm == 0 &&
        body.wheel_pose_state().yaw_mrad == 0);
  check(body.wheel_pose_state().quality == desk_robot::WheelPoseIntegrator::Quality::Degraded);
  check(body.wheel_pose_state().heading_quality == desk_robot::WheelPoseIntegrator::Quality::Valid);
  check(body.wheel_pose_state().xy_quality == desk_robot::WheelPoseIntegrator::Quality::Unavailable);

  verify_active_telemetry(body, receiver);

  if (lose_encoder) {
    // A missing wheel during an active command is NOT zero measured travel,
    // and the previous signed displacement cannot be extrapolated from PWM.
    angles.angle[1].valid = false;
    body.set_accessories(angles, 478);
    check(body.wheel_pose_state().origin == 0);
    check(body.wheel_pose_state().quality ==
          desk_robot::WheelPoseIntegrator::Quality::Unavailable);
    check(!body.wheel_pair_receipt().valid);
    check(!body.wheel_angle_capture(false).continuous() &&
          !body.wheel_angle_capture(true).continuous());
    const auto wire = request(body, receiver, "pose\r\n", 478, 478000);
    check(wire ==
          "{\"v\":2,\"body_boot\":602,\"origin\":0,\"seq\":2,"
          "\"sample_us\":478000,\"x_mm\":0,\"y_mm\":0,"
          "\"yaw_mrad\":0,\"quality\":\"unavailable\",\"heading_quality\":\"unavailable\",\"xy_quality\":\"unavailable\"}");
    // Restoring validity on the same cached conversion cannot restore pose.
    angles.angle[1].valid = true;
    body.set_accessories(angles, 479);
    check(body.wheel_pose_state().origin == 0 && !body.wheel_pair_receipt().valid);
    return;
  }

  // Inject MPU6050 low-g pickup BEFORE any watchdog expiry while Valid & armed.
  imu.low_g_irq = true;
  imu.low_g_event_seq = 1;
  imu.at_ms = 480;
  body.set_imu(imu);
  check(!body.state().armed && body.state().left == 0 && body.state().right == 0);
  check(request(body, receiver, "pose\r\n", 481, 481000).find(
      "\"quality\":\"unavailable\"") != std::string::npos);
  check(request(body, receiver, "aux\r\n", 481, 0).find(
      "\"wheel_travel_qualified\":false") != std::string::npos);
  check(body.drive_remaining(481) == 0 && body.watchdog_remaining(481) == 0);
  check(request(body, receiver, "arm\r\n", 481, 481000) ==
        "ERR arm imu_low_g_latched");
  check(body.wheel_pose_state().origin == 0);
  check(body.wheel_pose_state().quality == desk_robot::WheelPoseIntegrator::Quality::Unavailable);
  check(!body.wheel_pair_receipt().valid);
  check(!body.wheel_angle_capture(false).continuous() &&
        !body.wheel_angle_capture(true).continuous());
  check(!body.start_local_pose_origin(481));
  body.set_accessories(angles, 482); // cached pre-pickup packet cannot restore origin
  check(body.wheel_pose_state().origin == 0);
}
void verify_slow_lift_invalidates_origin_without_low_g() {
  for (const bool prior_front : {false, true}) {
    desk_robot::CliffGuard guard;
    desk_robot::CliffConfig cfg{};
    cfg.calibrated = true;
    cfg.freshness_ms = 200;
    cfg.front_obstacle_mm = 100;
    cfg.front_max_mm = 1300;
    for (auto& f : cfg.floor) f = {30, 70};
    check(guard.configure(cfg));
    const auto sweep = [&guard](std::uint32_t at, std::uint16_t floor) {
      for (std::uint8_t lane = 0; lane < desk_robot::kFloorSensorCount; ++lane)
        guard.sample(lane, floor, true, at);
      guard.sample(4, 300, true, at);
    };
    sweep(100, 45);
    check(guard.try_rearm(100));
    desk_robot::BodyControl body(desk_robot::BodyProfile::StepperGuarded, &guard);
    desk_robot::LineReceiver receiver;
    desk_robot::LineReceiver usb(true);
    body.set_boot_epoch(602);
    body.require_imu_for_motion(true);
    body.set_imu_identity(4, 0x68, 0);
    desk_robot::ImuYawCapture::Calibration yaw{};
    yaw.axis = 2; yaw.sign = 1;
    yaw.max_rate_raw = 500; yaw.bias_uncertainty_raw = 20;
    yaw.scale_error_ppm = 20000;
    yaw.accel_norm_min_raw = 12000; yaw.accel_norm_max_raw = 20000;
    yaw.temp_min_raw = -1000; yaw.temp_max_raw = 1000;
    yaw.max_gap_ms = 200; yaw.max_age_ms = 150;
    yaw.max_yaw_error_urad = 500000;
    check(body.configure_imu_yaw_capture(yaw));
    check(body.configure_wheel_angle_capture(4000, 4000, 200, 150));
    check(body.configure_wheel_pair_skew(25));
    desk_robot::WheelPoseIntegrator::Calibration geom{};
    geom.left_nm_per_count = geom.right_nm_per_count = 100000;
    geom.left_forward_sign = 1; geom.right_forward_sign = -1;
    geom.track_width_mm = 100; geom.max_pair_step_mm = 25;
    geom.max_pair_skew_ms = 25; geom.max_imu_skew_ms = 50;
    geom.max_age_ms = 200; geom.wheel_error_ppm = 10000;
    geom.imu_alignment_error_urad = 1000;
    geom.max_wheel_gyro_residual_urad = 50000;
    geom.max_xy_error_mm = 30; geom.max_yaw_error_urad = 500000;
    geom.stationary_gyro_step_urad = 500; geom.stationary_pairs_required = 3;
    check(body.configure_wheel_pose(geom));

    desk_robot::BerryReading imu{};
    imu.model = desk_robot::BerryModel::Mpu6050;
    imu.valid = imu.low_g_status_valid = true;
    imu.accel[2] = 16384;
    imu.temperature_raw = 100;
    desk_robot::AccessoryReadings angles{};
    for (unsigned i = 1; i <= 2; ++i) {
      angles.angle[i].present = angles.angle[i].valid = true;
      angles.angle[i].magnet_status = 0x20;
      angles.angle[i].angle = 100;
    }
    for (std::uint32_t seq = 1; seq <= 4; ++seq) {
      const auto at = seq * 100U;
      imu.at_ms = at + 5;
      body.set_imu(imu);
      angles.angle[1].at_ms = at;
      angles.angle[2].at_ms = at + 10;
      angles.angle[1].sample_seq = angles.angle[2].sample_seq = seq;
      sweep(at + 10, 45);
      body.set_accessories(angles, at + 10);
    }
    check(body.start_local_pose_origin(410));
    check(request(body, receiver, "arm\r\n", 420, 420000) == "OK arm");
    check(request(body, receiver, "drive 20 20 250\r\n", 430, 430000).find("OK drive") == 0);
    sweep(450, 60);
    body.tick(450);
    check(body.state().armed && body.wheel_pose_state().origin == 1);
    if (prior_front) {
      guard.sample(4, 80, true, 455);
      body.tick(455);
      check(!body.state().armed && body.wheel_pose_state().origin == 1);
    }
    // Slow, level pickup can retain 1 g acceleration and never trigger low-g.
    sweep(460, 71);
    body.tick(460);
    check(!body.state().armed && body.state().left == 0 && body.state().right == 0);
    check(guard.fault() == (prior_front ? desk_robot::CliffFault::FrontObstacle
                                      : desk_robot::CliffFault::FloorOutOfRange));
    check(body.wheel_pose_state().origin == 0 && !body.wheel_pair_receipt().valid);
    imu.at_ms = 465;
    body.set_imu(imu);
    angles.angle[1].at_ms = 465;
    angles.angle[2].at_ms = 470;
    angles.angle[1].sample_seq = angles.angle[2].sample_seq = 5;
    body.set_accessories(angles, 470);
    check(!body.wheel_pair_receipt().valid);
    check(!body.wheel_angle_capture(false).continuous() &&
          !body.wheel_angle_capture(true).continuous());
    sweep(480, 45);
    check(!body.start_local_pose_origin(480));
    check(request(body, receiver, "rearm\r\n", 480, 480000) == "ERR rearm local_only");
    check(request(body, usb, "rearm\r\n", 480, 480000) == "OK rearm");
    check(request(body, receiver, "arm\r\n", 481, 481000) == "OK arm");
    check(body.state().left == 0 && body.state().right == 0 &&
          body.wheel_pose_state().origin == 0);
  }
}
// Synthetic AS5600 samples at both sides of the 12-bit rollover, with no
// commanded motion and fixed gyro yaw. The motor output is not pose evidence.
class StationaryEncoderFixture {
 public:
  using Integrator = desk_robot::WheelPoseIntegrator;

  StationaryEncoderFixture() {
    Integrator::Calibration geom{};
    geom.left_nm_per_count = geom.right_nm_per_count = 100000;
    geom.left_forward_sign = 1; geom.right_forward_sign = -1;
    geom.track_width_mm = 100; geom.max_pair_step_mm = 25;
    geom.max_pair_skew_ms = 25; geom.max_imu_skew_ms = 50;
    geom.max_age_ms = 200; geom.wheel_error_ppm = 10000;
    geom.imu_alignment_error_urad = 1000;
    geom.max_wheel_gyro_residual_urad = 50000;
    geom.max_xy_error_mm = 30; geom.max_yaw_error_urad = 500000;
    geom.stationary_gyro_step_urad = 500; geom.stationary_pairs_required = 3;
    check(pose.configure(geom));
    check(left_.configure(4000, 200, 150));
    check(right_.configure(4000, 200, 150));
    check(pair_.configure(25));
    l_.angle = 0;
    r_.angle = 4095;
    check(sample(0, 0) == desk_robot::WheelPairCapture::Result::Waiting);
    for (int i = 0; i < 3; ++i) check(observe(0, 0));
    check(pose.start_origin(410));
  }

  bool observe(int left_delta, int right_delta) {
    check(sample(left_delta, right_delta) == desk_robot::WheelPairCapture::Result::Paired);
    Integrator::Evidence e{};
    e.wheel = pair_.receipt();
    check(e.wheel.left_delta == left_delta && e.wheel.right_delta == right_delta);
    e.imu_valid = true;
    e.imu_segment = 1;
    e.imu_at_ms = l_.at_ms + 5U;
    return pose.observe(e, r_.at_ms);
  }

  Integrator pose;

 private:
  desk_robot::WheelPairCapture::Result sample(int left_delta, int right_delta) {
    const auto update = [](desk_robot::AngleRaw& angle, int delta, std::uint32_t ms) {
      angle.present = angle.valid = true;
      angle.magnet_status = 0x20;
      angle.angle = static_cast<std::uint16_t>((angle.angle + 4096 + delta) % 4096);
      angle.at_ms = ms;
      ++angle.sample_seq;
    };
    now_ += 100U;
    update(l_, left_delta, now_);
    update(r_, right_delta, now_ + 10U);
    const auto left = left_.observe(l_, r_.at_ms);
    const auto right = right_.observe(r_, r_.at_ms);
    return pair_.observe(left, right, l_, r_, left_.last_delta(),
                         right_.last_delta(), r_.at_ms);
  }

  desk_robot::WheelAngleCapture left_, right_;
  desk_robot::WheelPairCapture pair_;
  desk_robot::AngleRaw l_{}, r_{};
  std::uint32_t now_ = 0;
};

// Bounded jitter must not walk the reported pose across the desk, nor keep an
// origin valid forever after its conservative error budget is exhausted.
void verify_stationary_encoder_jitter() {
  using Quality = desk_robot::WheelPoseIntegrator::Quality;
  StationaryEncoderFixture fixture;
  bool degraded = false, retired = false;
  constexpr std::uint32_t overnight_pairs = 8U * 60U * 60U * 10U;
  for (std::uint32_t i = 0; i < overnight_pairs; ++i) {
    // Raw angles fluctuate by one count around their respective baselines.
    const int delta = (i % 4U == 0U || i % 4U == 3U) ? 1 : -1;
    const bool accepted = fixture.observe(delta, -delta);
    const auto& state = fixture.pose.state();
    check(state.x_mm == 0 && state.y_mm == 0 && state.yaw_mrad == 0);
    if (!accepted) retired = true;
    if (retired) {
      check(state.origin == 0 && state.quality == Quality::Unavailable);
    } else {
      check(state.origin == 1 && state.sample_seq == i + 4U);
      check(state.xy_error_mm > 0);
      if (state.quality == Quality::Degraded) degraded = true;
    }
  }
  check(degraded && retired);
  check(!fixture.pose.stationary_origin_ready());
}

void verify_slow_external_encoder_motion() {
  // Sustained one-count increments can be real slow external motion, even
  // with zero motor output. A per-delta deadband would erase this travel.
  StationaryEncoderFixture fixture;
  for (int i = 0; i < 20; ++i) check(fixture.observe(1, -1));
  check(fixture.pose.state().x_mm == 2 &&
        fixture.pose.state().quality == desk_robot::WheelPoseIntegrator::Quality::Degraded &&
        fixture.pose.state().heading_quality == desk_robot::WheelPoseIntegrator::Quality::Valid &&
        fixture.pose.state().xy_quality == desk_robot::WheelPoseIntegrator::Quality::Unavailable);
}

void verify_external_traction_attestation_gate() {
  using Quality = desk_robot::WheelPoseIntegrator::Quality;
  desk_robot::BodyControl body;
  desk_robot::LineReceiver receiver;
  body.set_boot_epoch(701);
  body.require_imu_for_motion(true);
  body.set_imu_identity(4, 0x68, 0);
  desk_robot::ImuYawCapture::Calibration yaw{};
  yaw.axis = 2; yaw.sign = 1;
  yaw.max_rate_raw = 500; yaw.bias_uncertainty_raw = 20;
  yaw.scale_error_ppm = 20000;
  yaw.accel_norm_min_raw = 12000; yaw.accel_norm_max_raw = 20000;
  yaw.temp_min_raw = -1000; yaw.temp_max_raw = 1000;
  yaw.max_gap_ms = 200; yaw.max_age_ms = 150;
  yaw.max_yaw_error_urad = 500000;
  check(body.configure_imu_yaw_capture(yaw));
  check(body.configure_wheel_angle_capture(4000, 4000, 200, 150));
  check(body.configure_wheel_pair_skew(25));
  desk_robot::WheelPoseIntegrator::Calibration geom{};
  geom.left_nm_per_count = geom.right_nm_per_count = 100000;
  geom.left_forward_sign = 1; geom.right_forward_sign = -1;
  geom.track_width_mm = 100; geom.max_pair_step_mm = 25;
  geom.max_pair_skew_ms = 25; geom.max_imu_skew_ms = 50;
  geom.max_age_ms = 200; geom.wheel_error_ppm = 10000;
  geom.imu_alignment_error_urad = 1000;
  geom.max_wheel_gyro_residual_urad = 50000;
  geom.max_xy_error_mm = 30; geom.max_yaw_error_urad = 500000;
  geom.stationary_gyro_step_urad = 500; geom.stationary_pairs_required = 3;
  check(body.configure_wheel_pose(geom));

  desk_robot::BerryReading imu{};
  imu.model = desk_robot::BerryModel::Mpu6050;
  imu.valid = imu.low_g_status_valid = true;
  imu.accel[2] = 16384;
  imu.temperature_raw = 100;
  desk_robot::AccessoryReadings angles{};
  for (unsigned i = 1; i <= 2; ++i) {
    angles.angle[i].present = angles.angle[i].valid = true;
    angles.angle[i].magnet_status = 0x20;
    angles.angle[i].angle = 100;
  }
  for (std::uint32_t seq = 1; seq <= 4; ++seq) {
    const auto at = seq * 100U;
    imu.at_ms = at + 5;
    body.set_imu(imu);
    angles.angle[1].at_ms = at;
    angles.angle[2].at_ms = at + 10;
    angles.angle[1].sample_seq = angles.angle[2].sample_seq = seq;
    body.set_accessories(angles, at + 10);
  }
  check(body.start_local_pose_origin(410));
  check(body.wheel_pose_state().origin == 1);
  check(!body.ground_traction_fresh(410));

  // Reject missing qualification, wrong boot, wrong origin, zero/overlong window,
  // stale timestamp, and any UART forgery attempt.
  desk_robot::GroundTractionAttestation bad{};
  check(!body.attest_ground_traction(bad, 415));
  bad.ground_contact_qualified = true;
  bad.boot_epoch = 700; bad.origin = 1; bad.attested_at_ms = 415; bad.valid_for_ms = 120;
  check(!body.attest_ground_traction(bad, 415));
  bad.boot_epoch = 701; bad.origin = 2;
  check(!body.attest_ground_traction(bad, 415));
  bad.origin = 1; bad.valid_for_ms = desk_robot::BodyControl::kMaxGroundTractionWindowMs + 1;
  check(!body.attest_ground_traction(bad, 415));
  bad.valid_for_ms = 120; bad.attested_at_ms = 200;
  check(!body.attest_ground_traction(bad, 415));
  check(request(body, receiver, "traction 1\r\n", 415, 415000) ==
        "ERR input unknown_command");

  // External attestation covering [420, 630] must not qualify the pre-coverage
  // [400..490, 410..500] interval. Sending a stationary baseline pair inside
  // the covered window establishes fresh wheel bounds without triggering slip lock;
  // subsequent covered translation qualifies valid XY.
  desk_robot::GroundTractionAttestation ok{701, 1, 420, 120, true};
  check(body.attest_ground_traction(ok, 420));
  check(body.ground_traction_fresh(500));
  imu.at_ms = 495;
  body.set_imu(imu);
  angles.angle[1].at_ms = 490;
  angles.angle[2].at_ms = 500;
  angles.angle[1].sample_seq = angles.angle[2].sample_seq = 5;
  body.set_accessories(angles, 500);
  check(body.wheel_pose_state().x_mm == 0);
  check(body.wheel_pose_state().xy_quality == Quality::Unavailable &&
        body.wheel_pose_state().heading_quality == Quality::Valid &&
        body.wheel_pose_state().quality == Quality::Valid);

  check(body.attest_ground_traction({701, 1, 510, 120, true}, 510));
  imu.at_ms = 595;
  body.set_imu(imu);
  angles.angle[1].at_ms = 590;
  angles.angle[2].at_ms = 600;
  angles.angle[1].sample_seq = angles.angle[2].sample_seq = 6;
  angles.angle[1].angle = 110;
  angles.angle[2].angle = 90;
  body.set_accessories(angles, 600);
  check(body.wheel_pose_state().x_mm == 1);
  check(body.wheel_pose_state().xy_quality == Quality::Valid &&
        body.wheel_pose_state().heading_quality == Quality::Valid &&
        body.wheel_pose_state().quality == Quality::Valid);
  const auto ok_wire = request(body, receiver, "pose\r\n", 600, 600000);
  check(ok_wire.find("\"xy_quality\":\"valid\"") != std::string::npos);

  // Expiry of the traction window leaves the next wheel translation unverified
  // (xy_quality returns to Unavailable even with valid IMU yaw agreement).
  imu.at_ms = 695;
  body.set_imu(imu);
  angles.angle[1].at_ms = 690;
  angles.angle[2].at_ms = 700;
  angles.angle[1].sample_seq = angles.angle[2].sample_seq = 7;
  angles.angle[1].angle = 120;
  angles.angle[2].angle = 80;
  check(!body.ground_traction_fresh(700));
  body.set_accessories(angles, 700);
  check(body.wheel_pose_state().xy_quality == Quality::Unavailable &&
        body.wheel_pose_state().heading_quality == Quality::Valid &&
        body.wheel_pose_state().quality == Quality::Degraded);
  const auto slipped_wire = request(body, receiver, "pose\r\n", 700, 700000);
  check(slipped_wire.find("\"xy_quality\":\"unavailable\"") != std::string::npos);

  // Re-attesting after unverified translation cannot clear the origin's slip lock;
  // recovering via a new stationary origin clears only while safe and revokes on pickup.
  check(body.attest_ground_traction({701, 1, 705, 120, true}, 705));
  imu.at_ms = 795;
  body.set_imu(imu);
  angles.angle[1].at_ms = 790;
  angles.angle[2].at_ms = 800;
  angles.angle[1].sample_seq = angles.angle[2].sample_seq = 8;
  angles.angle[1].angle = 130;
  angles.angle[2].angle = 70;
  body.set_accessories(angles, 800);
  check(body.wheel_pose_state().xy_quality == Quality::Unavailable);

  angles.angle[1].valid = false;
  body.set_accessories(angles, 810);
  check(body.wheel_pose_state().origin == 0);
  angles.angle[1].valid = true;

  for (std::uint32_t seq = 9; seq <= 12; ++seq) {
    const auto at = seq * 100U;
    imu.at_ms = at + 5;
    body.set_imu(imu);
    angles.angle[1].at_ms = at;
    angles.angle[2].at_ms = at + 10;
    angles.angle[1].sample_seq = angles.angle[2].sample_seq = seq;
    body.set_accessories(angles, at + 10);
  }
  check(body.start_local_pose_origin(1210));
  check(body.wheel_pose_state().origin == 2);
  check(!body.ground_traction_fresh(1210));
  check(!body.attest_ground_traction({701, 1, 1220, 120, true}, 1220));
  check(body.attest_ground_traction({701, 2, 1220, 120, true}, 1220));
  check(body.ground_traction_fresh(1220));
  imu.low_g_irq = true;
  imu.low_g_event_seq = 1;
  imu.at_ms = 1230;
  body.set_imu(imu);
  check(!body.ground_traction_fresh(1230));
  check(!body.attest_ground_traction({701, 2, 1235, 120, true}, 1235));
}

struct TractionCoverageRig {
  desk_robot::BodyControl body{};
  desk_robot::BerryReading imu{};
  desk_robot::AccessoryReadings angles{};
  std::uint32_t base_ms = 0;

  explicit TractionCoverageRig(std::uint32_t boot_epoch,
                               std::uint32_t clock_base_ms = 0)
      : base_ms(clock_base_ms) {
    body.set_boot_epoch(boot_epoch);
    body.require_imu_for_motion(true);
    body.set_imu_identity(4, 0x68, 0);
    desk_robot::ImuYawCapture::Calibration yaw{};
    yaw.axis = 2; yaw.sign = 1;
    yaw.max_rate_raw = 500; yaw.bias_uncertainty_raw = 20;
    yaw.scale_error_ppm = 20000;
    yaw.accel_norm_min_raw = 12000; yaw.accel_norm_max_raw = 20000;
    yaw.temp_min_raw = -1000; yaw.temp_max_raw = 1000;
    yaw.max_gap_ms = 200; yaw.max_age_ms = 150;
    yaw.max_yaw_error_urad = 500000;
    check(body.configure_imu_yaw_capture(yaw));
    check(body.configure_wheel_angle_capture(4000, 4000, 200, 150));
    check(body.configure_wheel_pair_skew(25));
    desk_robot::WheelPoseIntegrator::Calibration geom{};
    geom.left_nm_per_count = geom.right_nm_per_count = 100000;
    geom.left_forward_sign = 1; geom.right_forward_sign = -1;
    geom.track_width_mm = 100; geom.max_pair_step_mm = 25;
    geom.max_pair_skew_ms = 25; geom.max_imu_skew_ms = 50;
    geom.max_age_ms = 200; geom.wheel_error_ppm = 10000;
    geom.imu_alignment_error_urad = 1000;
    geom.max_wheel_gyro_residual_urad = 50000;
    geom.max_xy_error_mm = 30; geom.max_yaw_error_urad = 500000;
    geom.stationary_gyro_step_urad = 500; geom.stationary_pairs_required = 3;
    check(body.configure_wheel_pose(geom));

    imu.model = desk_robot::BerryModel::Mpu6050;
    imu.valid = imu.low_g_status_valid = true;
    imu.accel[2] = 16384;
    imu.temperature_raw = 100;
    for (unsigned i = 1; i <= 2; ++i) {
      angles.angle[i].present = angles.angle[i].valid = true;
      angles.angle[i].magnet_status = 0x20;
      angles.angle[i].angle = 100;
    }
    for (std::uint32_t seq = 1; seq <= 4; ++seq) {
      push_pair(seq, seq * 100U, seq * 100U + 10U, seq * 100U + 5U,
                seq * 100U + 10U, 100, 100);
    }
    check(body.start_local_pose_origin(at(410U)));
    check(body.wheel_pose_state().origin == 1);
  }

  std::uint32_t at(std::uint32_t offset_ms) const {
    return base_ms + offset_ms;
  }

  void push_pair(std::uint32_t seq, std::uint32_t left_off,
                 std::uint32_t right_off, std::uint32_t imu_off,
                 std::uint32_t now_off, int left_angle, int right_angle) {
    imu.at_ms = at(imu_off);
    body.set_imu(imu);
    angles.angle[1].at_ms = at(left_off);
    angles.angle[2].at_ms = at(right_off);
    angles.angle[1].sample_seq = angles.angle[2].sample_seq = seq;
    angles.angle[1].angle = static_cast<std::uint16_t>(left_angle);
    angles.angle[2].angle = static_cast<std::uint16_t>(right_angle);
    body.set_accessories(angles, at(now_off));
  }
};

void verify_traction_interval_coverage_and_rollover() {
  using Quality = desk_robot::WheelPoseIntegrator::Quality;

  // 1. Pre-coverage displacement: attestation begins at 420 after seq=4 (400, 410).
  // Moving on seq=5 (490, 500) must not qualify XY and must latch unverified slip.
  {
    TractionCoverageRig rig(701);
    check(rig.body.attest_ground_traction({701, 1, 420, 200, true}, 420));
    rig.push_pair(5, 490, 500, 495, 500, 110, 90);
    check(rig.body.wheel_pose_state().x_mm == 1);
    check(rig.body.wheel_pose_state().xy_quality == Quality::Unavailable &&
          rig.body.wheel_pose_state().quality == Quality::Degraded);
    check(rig.body.attest_ground_traction({701, 1, 510, 200, true}, 510));
    rig.push_pair(6, 590, 600, 595, 600, 120, 80);
    check(rig.body.wheel_pose_state().xy_quality == Quality::Unavailable);
  }

  // 2. Window starting between previous left (400) and right (410) wheel samples.
  {
    TractionCoverageRig rig(701);
    check(rig.body.attest_ground_traction({701, 1, 405, 200, true}, 415));
    rig.push_pair(5, 490, 500, 495, 500, 110, 90);
    check(rig.body.wheel_pose_state().xy_quality == Quality::Unavailable);
  }

  // 3. Window starting between stationary baseline wheel samples (490 and 500).
  {
    TractionCoverageRig rig(701);
    rig.push_pair(5, 490, 500, 495, 500, 100, 100);
    check(rig.body.attest_ground_traction({701, 1, 495, 200, true}, 500));
    rig.push_pair(6, 590, 600, 595, 600, 110, 90);
    check(rig.body.wheel_pose_state().xy_quality == Quality::Unavailable);
  }

  // 4a. Newly arriving attestation (attested at 505) on previously captured samples (490, 500).
  {
    TractionCoverageRig rig(701);
    check(rig.body.attest_ground_traction({701, 1, 505, 120, true}, 505));
    check(rig.body.ground_traction_fresh(510));
    rig.push_pair(5, 490, 500, 495, 510, 110, 90);
    check(rig.body.wheel_pose_state().xy_quality == Quality::Unavailable);
  }

  // 4b. Attestation arriving at 505 after stationary baseline pair (490, 500) was consumed.
  {
    TractionCoverageRig rig(701);
    rig.push_pair(5, 490, 500, 495, 500, 100, 100);
    check(rig.body.attest_ground_traction({701, 1, 505, 120, true}, 505));
    rig.push_pair(6, 590, 600, 595, 600, 110, 90);
    check(rig.body.wheel_pose_state().xy_quality == Quality::Unavailable);
  }

  // 5a. Gap between non-overlapping attestations ([420, 520] then [525, 675]) breaks span.
  {
    TractionCoverageRig rig(701);
    check(rig.body.attest_ground_traction({701, 1, 420, 100, true}, 420));
    rig.push_pair(5, 490, 500, 495, 500, 100, 100);
    check(rig.body.attest_ground_traction({701, 1, 525, 150, true}, 525));
    rig.push_pair(6, 590, 600, 595, 600, 110, 90);
    check(rig.body.wheel_pose_state().xy_quality == Quality::Unavailable);
  }

  // 5b. Transient safety fault (touch trip at 510..515) revokes prior coverage across overlap.
  {
    TractionCoverageRig rig(701);
    check(rig.body.attest_ground_traction({701, 1, 420, 200, true}, 420));
    rig.push_pair(5, 490, 500, 495, 500, 100, 100);
    rig.body.set_touch(true, 510);
    check(!rig.body.ground_traction_fresh(510));
    rig.body.set_touch(false, 515);
    check(rig.body.attest_ground_traction({701, 1, 520, 200, true}, 520));
    rig.push_pair(6, 590, 600, 595, 600, 110, 90);
    check(rig.body.wheel_pose_state().xy_quality == Quality::Unavailable);
  }

  // 6. uint32_t millis() rollover across 0xFFFFFFFF -> 0x00000000 (covered positive + negative).
  constexpr std::uint32_t kRolloverBase = 0xFFFFFF90U - 410U;
  {
    TractionCoverageRig rig(702, kRolloverBase);
    check(rig.body.attest_ground_traction(
        {702, 1, rig.at(420), 120, true}, rig.at(420)));
    rig.push_pair(5, 490, 500, 495, 500, 100, 100);
    check(rig.body.attest_ground_traction(
        {702, 1, rig.at(510), 150, true}, rig.at(510)));
    rig.push_pair(6, 590, 600, 595, 600, 110, 90);
    check(rig.body.wheel_pose_state().x_mm == 1);
    check(rig.body.wheel_pose_state().xy_quality == Quality::Valid &&
          rig.body.wheel_pose_state().heading_quality == Quality::Valid &&
          rig.body.wheel_pose_state().quality == Quality::Valid);
  }
  {
    TractionCoverageRig rig(703, kRolloverBase);
    rig.push_pair(5, 490, 500, 495, 500, 100, 100);
    // Begins between staggered baseline samples across wrap approach (0xFFFFFFE5).
    check(rig.body.attest_ground_traction(
        {703, 1, rig.at(495), 200, true}, rig.at(522)));
    rig.push_pair(6, 590, 600, 595, 600, 110, 90);
    check(rig.body.wheel_pose_state().xy_quality == Quality::Unavailable);
  }
  // 7. Identical repeat is an idempotent no-op, whereas same timestamp with
  //    altered duration cannot silently extend coverage (#919).
  {
    TractionCoverageRig rig(704);
    check(rig.body.attest_ground_traction({704, 1, 420, 100, true}, 420));
    rig.push_pair(5, 490, 500, 495, 500, 100, 100);
    check(rig.body.attest_ground_traction({704, 1, 420, 100, true}, 450));
    check(rig.body.ground_traction_fresh(520));
    check(!rig.body.ground_traction_fresh(521));
    check(!rig.body.attest_ground_traction({704, 1, 420, 200, true}, 500));
    check(!rig.body.ground_traction_fresh(500));
  }
}
}  // namespace

int main() {
  verify();
  verify_poll_flood_and_malformed_frames();
  verify_pose_capacity_failure_preserves_clock_and_sequence();
  verify_wheel_capture_stays_read_only();
  verify_wheel_epoch_recovery();
  verify_angle_qualification_telemetry();
  verify_paired_wheel_acquisitions();
  verify_imu_yaw_never_promotes_pose();
  verify_qualified_pose_is_never_implicit_navigation();
  verify_stationary_encoder_jitter();
  verify_slow_external_encoder_motion();
  verify_commanded_motion_requires_measured_travel(false);
  verify_commanded_motion_requires_measured_travel(true);
  verify_slow_lift_invalidates_origin_without_low_g();
  verify_external_traction_attestation_gate();
  verify_traction_interval_coverage_and_rollover();
  return 0;
}
