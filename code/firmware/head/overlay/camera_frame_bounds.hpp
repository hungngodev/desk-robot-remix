#pragma once

#include <cstddef>
#include <cstdint>

namespace desk_robot {
namespace camera_frame_bounds_detail {
constexpr std::size_t kMaxEdge = 640;
constexpr std::size_t kMaxPixels = kMaxEdge * 480;
constexpr std::size_t kBytesPerPixel = 2;
}  // namespace camera_frame_bounds_detail

// Both RGB565 candidates are configured at QVGA or VGA. This is a buffer
// envelope, not an aspect ratio check: allow either orientation and any
// smaller rectangle within the VGA pixel budget. Validate before multiplying
// dimensions or reading the DMA frame buffer.
constexpr bool ValidRgb565Frame(std::size_t width, std::size_t height,
                                std::size_t bytes) {
    return width > 0 && height > 0 && width <= camera_frame_bounds_detail::kMaxEdge &&
           height <= camera_frame_bounds_detail::kMaxEdge &&
           width <= camera_frame_bounds_detail::kMaxPixels / height &&
           bytes == width * height * camera_frame_bounds_detail::kBytesPerPixel;
}

// Verify one complete JPEG codestream (no concatenated trailing image).
// Skips length-delimited marker payloads and stuffed/restart entropy bytes so
// embedded APP thumbnails/markers do not trigger false rejections.
inline bool ValidJpegFrame(const std::uint8_t* buf, std::size_t len) {
    if (!buf || len < 4 || len > 512 * 1024 ||
        buf[0] != 0xff || buf[1] != 0xd8 ||
        buf[len - 2] != 0xff || buf[len - 1] != 0xd9) {
        return false;
    }
    if (len == 4) return buf[2] == 0xff && buf[3] == 0xd9;
    if (buf[2] == 0xff && buf[3] == 0xd8) return false;
    if (len == 5 && buf[2] != 0xff) return true;
    std::size_t pos = 2;
    while (pos + 1 < len) {
        if (buf[pos] != 0xff) return false;
        while (pos < len && buf[pos] == 0xff) ++pos;
        if (pos >= len) return false;
        const std::uint8_t marker = buf[pos++];
        if (marker == 0x00 || (marker >= 0xd0 && marker <= 0xd7) || marker == 0x01) continue;
        if (marker == 0xd8) return false;
        if (marker == 0xd9) return pos == len;
        if (pos + 2 > len) return false;
        const std::size_t seg_len = (static_cast<std::size_t>(buf[pos]) << 8) | buf[pos + 1];
        if (seg_len < 2 || pos + seg_len > len) return false;
        pos += seg_len;
        if (marker != 0xda) continue;
        while (pos + 1 < len) {
            if (buf[pos] != 0xff) { ++pos; continue; }
            std::size_t next = pos + 1;
            while (next < len && buf[next] == 0xff) ++next;
            if (next >= len) return false;
            const std::uint8_t scan_m = buf[next];
            if (scan_m == 0x00 || (scan_m >= 0xd0 && scan_m <= 0xd7)) {
                pos = next + 1;
                continue;
            }
            break;
        }
    }
    return false;
}
}  // namespace desk_robot
