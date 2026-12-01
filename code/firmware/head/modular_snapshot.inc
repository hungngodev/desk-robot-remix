std::expected<std::vector<uint8_t>, std::string> Esp32Camera::SnapshotJpeg() {
    std::lock_guard<std::recursive_mutex> camera_lock(AccessMutex());
    // HTTP owns only the copied JPEG, not a framebuffer for future Explain.
    // Return the driver buffer on every exit while the camera lock is held.
    struct FrameRelease {
        camera_fb_t*& frame;
        ~FrameRelease() {
            if (frame) {
                esp_camera_fb_return(frame);
                frame = nullptr;
            }
        }
    } release{current_fb_};
    // Capture joins any previous encoder and discards queued frames before
    // obtaining a new frame. Never serve the last Explain frame as a snapshot.
    if (!Capture() || !current_fb_ || !current_fb_->buf || !current_fb_->len)
        return std::unexpected("Fresh camera capture failed");
    if (current_fb_->format == PIXFORMAT_JPEG) {
        // Native sensor JPEG is already compressed. Copy its bounded bytes
        // while Capture owns the frame buffer; never run an RGB565 encoder
        // on the microphone-sensitive Sense path. Reject truncated JPEGs.
        const size_t len = current_fb_->len;
        const uint8_t* buf = current_fb_->buf;
        if (!desk_robot::ValidJpegFrame(buf, len))
            return std::unexpected("Invalid camera JPEG frame");
        std::vector<uint8_t> result(buf, buf + len);
#ifdef CONFIG_BOARD_TYPE_DESK_ROBOT_SENSE_S3
        if (!CapturePermission().Allowed(camera_frame_grant_, esp_timer_get_time()))
            return std::unexpected("Camera permission retired during snapshot");
#endif
        return result;
    }
    // The board uses RGB565. Capture prepares the same byte-swapped buffer
    // used by the upstream Explain encoder, preserving camera color handling.
    if (current_fb_->format != PIXFORMAT_RGB565 || !encode_buf_)
        return std::unexpected("Unsupported snapshot pixel format");
    if (!desk_robot::ValidRgb565Frame(
            current_fb_->width, current_fb_->height, current_fb_->len))
        return std::unexpected("Invalid RGB565 snapshot frame");
    uint8_t* jpeg = nullptr;
    size_t len = 0;
    const bool ok = image_to_jpeg(encode_buf_, current_fb_->len,
        current_fb_->width, current_fb_->height, V4L2_PIX_FMT_RGB565, 80, &jpeg, &len);
    if (!ok || !desk_robot::ValidJpegFrame(jpeg, len)) {
        free(jpeg);
        return std::unexpected("JPEG encoding failed");
    }
    std::vector<uint8_t> result(jpeg, jpeg + len);
    free(jpeg);
#ifdef CONFIG_BOARD_TYPE_DESK_ROBOT_SENSE_S3
    if (!CapturePermission().Allowed(camera_frame_grant_, esp_timer_get_time()))
        return std::unexpected("Camera permission retired during snapshot");
#endif
    return result;
}
