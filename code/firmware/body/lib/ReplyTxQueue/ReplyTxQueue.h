#pragma once

#include <cstddef>
#include <cstdint>
#include <cstring>

namespace desk_robot {
enum class UrgentReplyKind : std::uint8_t { None = 0, Stop = 1, Halt = 2 };

// Complete normal replies are buffered without heap allocation. A separate
// pair of small urgent reply slots protects STOP/HALT acknowledgement from
// saturated status JSON, without ever preempting a partially sent frame.
template <std::size_t Capacity>
class ReplyTxQueue {
 public:
  static_assert(Capacity >= 4, "Reply TX queue needs a complete line");
  bool enqueue_line(const char* line) noexcept {
    if (line == nullptr) return false;
    std::size_t length = 0;
    if (!bounded_line_length(line, Capacity - 2, length) ||
        length + 2 > Capacity - count_) {
      ++dropped_;
      return false;
    }
    for (std::size_t i = 0; i < length; ++i) push(line[i]);
    push('\r');
    push('\n');
    return true;
  }


  // Called ONLY for a completed local STOP/HALT response, after the actuator
  // has already been stopped. The independent lane is not an emergency stop
  // implementation. Never truncate a prior partially transmitted JSON line.
  bool enqueue_priority_line(
      const char* line,
      UrgentReplyKind kind = UrgentReplyKind::None) noexcept {
    if (line == nullptr) return false;
    std::size_t length = 0;
    if (!bounded_line_length(line, kPriorityLineCapacity - 2, length)) {
      ++dropped_;
      return false;
    }
    const UrgentReplyKind resolved_kind = resolve_urgent_kind(line, kind);
    std::size_t slot = (priority_start_ + priority_count_) % kPrioritySlots;
    if (priority_count_ == kPrioritySlots) {
      // Preserve the oldest receipt (possibly already on the wire). A
      // duplicate tail must not exclude the other emergency command.
      slot = (priority_start_ + kPrioritySlots - 1) % kPrioritySlots;
      ++dropped_;
      if (!replaceable_duplicate(resolved_kind, slot)) return false;
    } else {
      ++priority_count_;
    }
    std::memcpy(priority_[slot], line, length);
    priority_[slot][length] = '\r';
    priority_[slot][length + 1] = '\n';
    priority_lengths_[slot] = length + 2;
    priority_kind_[slot] = resolved_kind;
    return true;
  }

  // HardwareSerial::availableForWrite reports already-free UART space.
  // Never enqueue more than 32 bytes per service cycle; urgent replies overtake
  // whole pending status lines only at a frame boundary.
  template <typename SerialPort>
  std::size_t drain(SerialPort& serial, std::size_t budget = 32) {
    if (pending() == 0 || budget == 0) return 0;
    const int available = serial.availableForWrite();
    if (available <= 0) return 0;
    std::size_t allowed = budget < 32 ? budget : 32;
    const std::size_t free = static_cast<std::size_t>(available);
    if (allowed > free) allowed = free;

    if (priority_count_ && !normal_line_partial_) {
      const std::size_t remaining =
          priority_lengths_[priority_start_] - priority_offset_;
      if (allowed > remaining) allowed = remaining;
      const std::size_t written = serial.write(
          reinterpret_cast<const std::uint8_t*>(
              priority_[priority_start_] + priority_offset_), allowed);
      const std::size_t accepted = written <= allowed ? written : allowed;
      priority_offset_ += accepted;
      if (priority_offset_ == priority_lengths_[priority_start_]) {
        priority_kind_[priority_start_] = UrgentReplyKind::None;
        priority_start_ = (priority_start_ + 1) % kPrioritySlots;
        --priority_count_;
        priority_offset_ = 0;
      }
      return accepted;
    }

    if (allowed > count_) allowed = count_;
    if (allowed > Capacity - front_) allowed = Capacity - front_;
    if (priority_count_ && normal_line_partial_) {
      // Finish only the already-started line, not the next queued status.
      for (std::size_t i = 0; i < allowed; ++i) {
        if (bytes_[front_ + i] == '\n') {
          allowed = i + 1;
          break;
        }
      }
    }
    if (!allowed) return 0;
    const std::size_t written = serial.write(
        reinterpret_cast<const std::uint8_t*>(bytes_ + front_), allowed);
    const std::size_t accepted = written <= allowed ? written : allowed;
    for (std::size_t i = 0; i < accepted; ++i)
      normal_line_partial_ = bytes_[front_ + i] != '\n';
    front_ = (front_ + accepted) % Capacity;
    count_ -= accepted;
    return accepted;
  }

  std::size_t pending() const noexcept {
    std::size_t result = count_;
    for (std::size_t i = 0; i < priority_count_; ++i)
      result += priority_lengths_[(priority_start_ + i) % kPrioritySlots];
    return result - priority_offset_;
  }
  std::size_t dropped() const noexcept { return dropped_; }

 private:
  static constexpr std::size_t kPrioritySlots = 2;
  static constexpr std::size_t kPriorityLineCapacity = 64;
  static UrgentReplyKind resolve_urgent_kind(const char* line,
                                               UrgentReplyKind explicit_kind) noexcept {
    if (explicit_kind != UrgentReplyKind::None) return explicit_kind;
    if (std::strcmp(line, "OK stop") == 0) return UrgentReplyKind::Stop;
    if (std::strcmp(line, "OK halt") == 0) return UrgentReplyKind::Halt;
    return UrgentReplyKind::None;
  }
  bool replaceable_duplicate(UrgentReplyKind incoming_kind,
                             std::size_t tail) const noexcept {
    if (incoming_kind == UrgentReplyKind::None) return false;
    const UrgentReplyKind opposite =
        incoming_kind == UrgentReplyKind::Stop ? UrgentReplyKind::Halt
                                               : UrgentReplyKind::Stop;
    return priority_kind_[priority_start_] == opposite &&
           priority_kind_[tail] == opposite;
  }

  // Reject an embedded frame delimiter before copying any bytes. The scan
  // stops at the queue's capacity even when a caller supplies oversized text,
  // so malformed replies cannot add unbounded work to the motor service loop.
  static bool bounded_line_length(const char* line, std::size_t maximum,
                                  std::size_t& length) noexcept {
    for (length = 0; length <= maximum; ++length) {
      const char value = line[length];
      if (value == '\0') return length != 0;
      if (value == '\r' || value == '\n') return false;
    }
    return false;
  }

  void push(char value) noexcept {
    bytes_[(front_ + count_) % Capacity] = value;
    ++count_;
  }
  char bytes_[Capacity]{};
  std::size_t front_ = 0;
  std::size_t count_ = 0;
  bool normal_line_partial_ = false;
  char priority_[kPrioritySlots][kPriorityLineCapacity]{};
  std::size_t priority_lengths_[kPrioritySlots]{};
  UrgentReplyKind priority_kind_[kPrioritySlots]{};
  std::size_t priority_start_ = 0;
  std::size_t priority_count_ = 0;
  std::size_t priority_offset_ = 0;
  std::size_t dropped_ = 0;
};
}  // namespace desk_robot
