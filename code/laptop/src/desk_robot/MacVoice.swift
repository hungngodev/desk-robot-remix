import AppKit
import AVFoundation
import Speech

func emit(_ fields: [String: Any]) {
    guard var data = try? JSONSerialization.data(withJSONObject: fields) else { return }
    data.append(10)
    FileHandle.standardOutput.write(data)
}

func decode(_ message: [String: Any]) -> AVAudioPCMBuffer? {
    guard let rate = message["rate"] as? Int, (8000...96000).contains(rate),
          let encoded = message["pcm"] as? String, let data = Data(base64Encoded: encoded),
          data.count > 0, data.count % 2 == 0, data.count <= 8_000_000,
          let format = AVAudioFormat(standardFormatWithSampleRate: Double(rate), channels: 1),
          let buffer = AVAudioPCMBuffer(pcmFormat: format, frameCapacity: UInt32(data.count / 2)),
          let samples = buffer.floatChannelData?[0] else { return nil }
    buffer.frameLength = buffer.frameCapacity
    data.withUnsafeBytes { bytes in
        for i in 0..<Int(buffer.frameLength) {
            samples[i] = Float(bytes.loadUnaligned(fromByteOffset: 2 * i, as: Int16.self)) / 32768
        }
    }
    return buffer
}

func micMenuTitle(_ status: String, retry: Bool?) -> String {
    let pending = retry.map { " · Retry saving " + ($0 ? "ON" : "OFF") } ?? ""
    return "Pip · " + status + pending
}

// Each capture task owns its tap. Revoke the task before removing the tap.
final class Device: NSObject {
    let item = NSStatusBar.system.statusItem(withLength: NSStatusItem.variableLength)
    let recognizer = SFSpeechRecognizer()
    var engine = AVAudioEngine()
    var player = AVAudioPlayerNode()
    var playback: String?
    var epoch = 0
    var enabled = false
    var micStatus = "starting"
    var micRetry: Bool?
    var revision = 0
    var phrase = 0
    var recognition: SFSpeechRecognitionTask?
    var finish: DispatchWorkItem?
    var tapping = false
    var words = ""
    var observing: NSObjectProtocol?

    override init() {
        super.init()
        item.button?.target = self
        item.button?.action = #selector(toggle)
        item.button?.toolTip = "Click to mute or enable Pip's microphone"
        NSWorkspace.shared.notificationCenter.addObserver(
            self, selector: #selector(sleeping), name: NSWorkspace.willSleepNotification, object: nil)
        NSWorkspace.shared.notificationCenter.addObserver(
            self, selector: #selector(waking), name: NSWorkspace.didWakeNotification, object: nil)
    }

    func showMicStatus() {
        item.button?.title = micMenuTitle(micStatus, retry: micRetry)
        if let retry = micRetry {
            let choice = retry ? "ON" : "OFF"
            item.button?.toolTip = "Click to retry saving microphone \(choice). Restart may restore the previous saved choice."
        } else {
            item.button?.toolTip = "Click to mute or enable Pip's microphone"
        }
    }

    func status(_ text: String) {
        micStatus = text
        showMicStatus()
        emit(["event": "mic", "epoch": epoch, "status": text])
    }

    @objc func toggle() {
        if let retry = micRetry {
            // Retry means the displayed save action, not a new live toggle.
            emit(["event": "toggle", "epoch": epoch, "retry": retry])
            return
        }
        if enabled {
            enabled = false
            reset()
            status("muted")
        }
        emit(["event": "toggle", "epoch": epoch])
    }

    @objc func sleeping() {
        reset()
        status(enabled ? "sleeping" : "muted")
    }

    @objc func waking() {
        listen()
    }

    func cancelRecognition() {
        revision += 1
        finish?.cancel()
        finish = nil
        recognition?.cancel()
        recognition = nil
        if tapping { engine.inputNode.removeTap(onBus: 0) }
        tapping = false
        words = ""
    }

    func reset() {
        if let token = observing { NotificationCenter.default.removeObserver(token) }
        observing = nil
        cancelRecognition()
        if let id = playback { end(id, false) }
        engine.stop()
        engine = AVAudioEngine()
        player = AVAudioPlayerNode()
    }

    func listen() {
        reset()
        guard enabled else { status("muted"); return }
        status("starting")
        let current = revision
        AVCaptureDevice.requestAccess(for: .audio) { allowed in
            DispatchQueue.main.async {
                guard current == self.revision else { return }
                guard allowed else { self.status("mic denied"); return }
                SFSpeechRecognizer.requestAuthorization { grant in
                    DispatchQueue.main.async {
                        guard current == self.revision else { return }
                        guard grant == .authorized else { self.status("speech denied"); return }
                        guard self.recognizer?.supportsOnDeviceRecognition == true else {
                            self.status("offline recognition unavailable")
                            return
                        }
                        do {
                            try self.engine.inputNode.setVoiceProcessingEnabled(true)
                            try self.engine.start()
                            self.observeDevice()
                            self.capture()
                        } catch {
                            self.reset()
                            self.status("input unavailable")
                        }
                    }
                }
            }
        }
    }

    func observeDevice() {
        guard observing == nil else { return }
        observing = NotificationCenter.default.addObserver(
            forName: .AVAudioEngineConfigurationChange, object: engine, queue: .main
        ) { [weak self] note in
            guard let self, let source = note.object as? AVAudioEngine, source === self.engine else { return }
            self.listen()
        }
    }

    func capture() {
        guard enabled, let recognizer, recognizer.supportsOnDeviceRecognition else { return }
        let current = revision
        let request = SFSpeechAudioBufferRecognitionRequest()
        request.requiresOnDeviceRecognition = true
        request.shouldReportPartialResults = true
        let input = engine.inputNode
        let format = input.outputFormat(forBus: 0)
        guard format.sampleRate > 0, format.channelCount > 0 else {
            reset()
            status("input unavailable")
            return
        }
        // Stream from before onset, including the first word while old output stops.
        input.installTap(onBus: 0, bufferSize: 1024, format: format) { buffer, _ in
            request.append(buffer)
        }
        tapping = true
        status("listening")
        recognition = recognizer.recognitionTask(with: request) { result, error in
            DispatchQueue.main.async {
                guard current == self.revision else { return }
                if let result {
                    let text = result.bestTranscription.formattedString
                    if !text.isEmpty && self.words.isEmpty {
                        self.phrase += 1
                        emit(["event": "onset", "epoch": self.epoch, "phrase": self.phrase])
                    }
                    if !text.isEmpty { self.words = text }
                    self.finish?.cancel()
                    if result.isFinal { self.complete(); return }
                    let work = DispatchWorkItem {
                        if current == self.revision { self.complete() }
                    }
                    self.finish = work
                    DispatchQueue.main.asyncAfter(deadline: .now() + 0.7, execute: work)
                } else if error != nil {
                    self.cancelRecognition()
                    self.status("reconnecting")
                    let next = self.revision
                    DispatchQueue.main.asyncAfter(deadline: .now() + 1) {
                        if next == self.revision { self.capture() }
                    }
                }
            }
        }
    }

    func complete() {
        if !words.isEmpty {
            emit(["event": "words", "epoch": epoch, "phrase": phrase, "text": words])
        }
        cancelRecognition()
        capture()
    }

    func end(_ id: String, _ played: Bool) {
        guard playback == id else { return }
        playback = nil
        player.stop()
        emit(["event": "ended", "id": id, "played": played])
    }

    func handle(_ message: [String: Any]) {
        guard let op = message["op"] as? String else { return }
        if op == "listen", let grant = message["epoch"] as? Int,
           let on = message["enabled"] as? Bool {
            epoch = grant
            enabled = on
            listen()
            return
        }
        if op == "mic_save" {
            guard let grant = message["epoch"] as? Int, grant == epoch else { return }
            if let retry = message["retry"] as? Bool {
                micRetry = retry
            } else if message["retry"] is NSNull {
                micRetry = nil
            } else {
                return
            }
            showMicStatus()
            return
        }
        guard let id = message["id"] as? String else { return }
        if op == "stop" { end(id, false); return }
        guard op == "play" else { return }
        if let old = playback { end(old, false) }
        playback = id
        guard let buffer = decode(message) else { end(id, false); return }
        if player.engine == nil { engine.attach(player) }
        engine.connect(player, to: engine.mainMixerNode, format: buffer.format)
        do {
            if !engine.isRunning { try engine.start() }
            observeDevice()
            player.scheduleBuffer(buffer, completionCallbackType: .dataPlayedBack) { _ in
                DispatchQueue.main.async { self.end(id, true) }
            }
            player.play()
        } catch { end(id, false) }
    }
}

if CommandLine.arguments.contains("--self-check") {
    let decoded = decode(["rate": 24000, "pcm": "AIAAAA=="])!
    withExtendedLifetime(decoded) {
        precondition(decoded.floatChannelData![0][0] == -1 && decoded.frameLength == 2)
    }
    precondition(decode(["rate": 0, "pcm": "AQ=="]) == nil)
    precondition(micMenuTitle("muted", retry: false) == "Pip · muted · Retry saving OFF")
    precondition(micMenuTitle("muted", retry: true) == "Pip · muted · Retry saving ON")
    precondition(micMenuTitle("listening", retry: nil) == "Pip · listening")
    exit(0)
}
let app = NSApplication.shared
app.setActivationPolicy(.accessory)
let device = Device()
DispatchQueue.global().async {
    while let line = readLine() {
        guard let fields = try? JSONSerialization.jsonObject(with: Data(line.utf8)) as? [String: Any]
            else { break }
        DispatchQueue.main.async { device.handle(fields) }
    }
    DispatchQueue.main.async {
        device.reset()
        app.terminate(nil)
    }
}
app.run()
