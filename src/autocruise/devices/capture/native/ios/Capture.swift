import AVFoundation
import CoreMediaIO
import Foundation

// Raw mode preserves the CLI recorder's PCM pipe. A session multiplexes
// ordered records on stdout. Identity and subscription changes cross stdin.
let args = CommandLine.arguments
guard args.count >= 3 else { exit(2) }
let managed = args[1] == "--session"
let plan = managed ? args[2] : "a"
let sampleRate = managed ? 16000.0 : Double(args[1]) ?? 16000.0
let channels = managed ? 1 : Int(args[2]) ?? 1
let selector = managed ? (readLine() ?? "") : (args.count > 3 ? args[3] : "")
let filter = managed && args.count > 3 ? readLine() : nil
let outputLock = NSLock()

func send(_ header: String, _ data: Data? = nil) {
    outputLock.lock()
    defer { outputLock.unlock() }
    let pipe = FileHandle.standardOutput
    pipe.write(Data((header + "\n").utf8))
    if let data { pipe.write(data) }
}

func fail(_ code: String) -> Never {
    if managed { send("error " + code) }
    else { FileHandle.standardError.write(Data((code + "\n").utf8)) }
    exit(1)
}

guard !managed || !selector.isEmpty else { fail("missing_identity") }
guard AVCaptureDevice.authorizationStatus(for: .video) == .authorized else {
    fail("video_permission_required")
}

func enableDiscovery() {
    var prop = CMIOObjectPropertyAddress(
        mSelector: CMIOObjectPropertySelector(kCMIOHardwarePropertyAllowScreenCaptureDevices),
        mScope: CMIOObjectPropertyScope(kCMIOObjectPropertyScopeGlobal),
        mElement: CMIOObjectPropertyElement(kCMIOObjectPropertyElementMain)
    )
    var allow: UInt32 = 1
    guard CMIOObjectSetPropertyData(
        CMIOObjectID(kCMIOObjectSystemObject),
        &prop,
        0,
        nil,
        UInt32(MemoryLayout<UInt32>.size),
        &allow
    ) == noErr else { fail("discovery_failed") }
}

func discover() -> [AVCaptureDevice] {
    AVCaptureDevice.DiscoverySession(
        deviceTypes: [.external], mediaType: .muxed, position: .unspecified
    ).devices.filter { $0.modelID.contains("iOS") }
}

var sources: [AVCaptureDevice] = []
enableDiscovery()
if args[1] == "--discovery" {
    // Keep the discovery client registered across Studio previews without
    // opening inputs or creating an AVCaptureSession. EOF means Studio exited.
    let discovery = AVCaptureDevice.DiscoverySession(
        deviceTypes: [.external], mediaType: .muxed, position: .unspecified
    )
    _ = discovery.devices
    DispatchQueue.global().async {
        while readLine() != nil {}
        exit(0)
    }
    withExtendedLifetime(discovery) { RunLoop.current.run() }
    exit(0)
}
// macOS can defer the screen capture assistant's next launch by ~10s.
// Keep discovery subscribed across that interval rather than abandoning it.
for _ in 0..<(managed ? 145 : 60) {
    RunLoop.current.run(until: Date().addingTimeInterval(0.1))
    sources = discover()
    if managed {
        // Discovery may report an unrelated iPhone before the selected one.
        // The USB side has already checked that the name is unambiguous.
        sources = sources.filter { $0.localizedName == selector }
    } else if !selector.isEmpty {
        sources = sources.filter {
            $0.localizedName.localizedCaseInsensitiveContains(selector) ||
            $0.uniqueID.localizedCaseInsensitiveContains(selector)
        }
    }
    if !sources.isEmpty { break }
}
guard sources.count == 1 else { fail(sources.isEmpty ? "source_missing" : "ambiguous_source") }
let device = sources[0]
if managed && args.count > 3 {
    guard let filter, !filter.isEmpty,
          device.localizedName.localizedCaseInsensitiveContains(filter) ||
          device.uniqueID.localizedCaseInsensitiveContains(filter) else { fail("identity_mismatch") }
}
let session = AVCaptureSession()
guard let input = try? AVCaptureDeviceInput(device: device),
      session.canAddInput(input) else { fail("input_unavailable") }
session.addInput(input)

final class H264 {
    private var format: CMFormatDescription?
    private var lengthSize = 0
    private var waitingForIDR = true
    private let startCode = Data([0, 0, 0, 1])

    private func configure(_ desc: CMFormatDescription) {
        guard desc.mediaSubType == .h264 else { fail("unsupported_codec") }
        let size = CMVideoFormatDescriptionGetDimensions(desc)
        var parameters = Data()
        var index = 0, total = 0
        var width: Int32 = 0
        repeat {
            var ptr: UnsafePointer<UInt8>?
            var count = 0
            let result = CMVideoFormatDescriptionGetH264ParameterSetAtIndex(
                desc, parameterSetIndex: index, parameterSetPointerOut: &ptr,
                parameterSetSizeOut: &count, parameterSetCountOut: &total,
                nalUnitHeaderLengthOut: &width)
            guard result == noErr, let ptr, (1...4).contains(width) else { fail("invalid_configuration") }
            parameters.append(startCode)
            parameters.append(ptr, count: count)
            index += 1
        } while index < total
        lengthSize = Int(width)
        send("config \(size.width) \(size.height) \(parameters.count)", parameters)
        format = desc
        waitingForIDR = true
    }

    func write(_ sample: CMSampleBuffer) {
        guard let desc = sample.formatDescription, let block = sample.dataBuffer else { return }
        if format != desc { configure(desc) }
        let size = CMBlockBufferGetDataLength(block)
        guard size > 0, size <= 8_000_000 else { fail("invalid_frame") }
        var bytes = Data(count: size)
        let status = bytes.withUnsafeMutableBytes { raw in
            CMBlockBufferCopyDataBytes(block, atOffset: 0, dataLength: size, destination: raw.baseAddress!)
        }
        guard status == noErr else { fail("unreadable_frame") }
        var data = Data()
        var offset = 0
        var idr = false
        while offset < size {
            guard size - offset >= lengthSize else { fail("invalid_length") }
            var count = 0
            for _ in 0..<lengthSize {
                count = (count << 8) | Int(bytes[offset])
                offset += 1
            }
            guard count > 0, count <= size - offset else { fail("truncated_frame") }
            if bytes[offset] & 31 == 5 { idr = true }
            data.append(startCode)
            data.append(bytes[offset..<(offset + count)])
            offset += count
        }
        if idr { waitingForIDR = false }
        guard !waitingForIDR else { return }
        let pts = CMTimeConvertScale(sample.presentationTimeStamp, timescale: 1_000_000, method: .default)
        let kind = idr ? "key" : "delta"
        send("\(kind) \(pts.value) \(data.count)", data)
    }
}

final class Video: NSObject, AVCaptureVideoDataOutputSampleBufferDelegate {
    var stream: H264?
    func captureOutput(_ output: AVCaptureOutput, didOutput sample: CMSampleBuffer,
                       from connection: AVCaptureConnection) {
        stream?.write(sample)
    }
}

final class Audio: NSObject, AVCaptureAudioDataOutputSampleBufferDelegate {
    var enabled = !managed
    func captureOutput(_ output: AVCaptureOutput, didOutput sample: CMSampleBuffer,
                       from connection: AVCaptureConnection) {
        guard enabled, let block = sample.dataBuffer else { return }
        let size = CMBlockBufferGetDataLength(block)
        guard let format = sample.formatDescription?.audioStreamBasicDescription,
              format.mSampleRate == sampleRate, format.mChannelsPerFrame == UInt32(channels),
              format.mBitsPerChannel == 16, size == sample.numSamples * channels * 2,
              size > 0 && size <= 65536 else { fail("invalid_pcm") }
        var data = Data(count: size)
        let status = data.withUnsafeMutableBytes { raw in
            CMBlockBufferCopyDataBytes(block, atOffset: 0, dataLength: size, destination: raw.baseAddress!)
        }
        guard status == noErr else { fail("unreadable_pcm") }
        if managed {
            let pts = CMTimeConvertScale(sample.presentationTimeStamp, timescale: 1_000_000, method: .default)
            send("pcm \(pts.value) \(size)", data)
        } else {
            FileHandle.standardOutput.write(data)
        }
    }
}

let videoQueue = DispatchQueue(label: "autocruise.video")
let audioQueue = DispatchQueue(label: "autocruise.audio")
let video = Video()
let audio = Audio()
if plan.contains("v") {
    let out = AVCaptureVideoDataOutput()
    out.alwaysDiscardsLateVideoFrames = false
    out.setSampleBufferDelegate(video, queue: videoQueue)
    guard session.canAddOutput(out) else { fail("video_unavailable") }
    session.addOutput(out)
    out.videoSettings = [:]
}
if plan.contains("a") {
    let out = AVCaptureAudioDataOutput()
    out.audioSettings = [
        AVFormatIDKey: kAudioFormatLinearPCM, AVSampleRateKey: sampleRate,
        AVNumberOfChannelsKey: channels, AVLinearPCMBitDepthKey: 16,
        AVLinearPCMIsFloatKey: false, AVLinearPCMIsBigEndianKey: false,
        AVLinearPCMIsNonInterleaved: false,
    ]
    out.setSampleBufferDelegate(audio, queue: audioQueue)
    guard session.canAddOutput(out) else { fail("audio_unavailable") }
    session.addOutput(out)
}

let disconnect = NotificationCenter.default.addObserver(
    forName: AVCaptureDevice.wasDisconnectedNotification, object: device, queue: nil
) { _ in fail("device_disconnected") }
let runtimeError = NotificationCenter.default.addObserver(
    forName: AVCaptureSession.runtimeErrorNotification, object: session, queue: nil
) { _ in fail("capture_failed") }

session.startRunning()
guard session.isRunning else { fail("startup_failed") }
if managed {
    send("ready")
    DispatchQueue.global().async {
        // Reconfiguring AVCaptureSession during playback can pause the app.
        // Acknowledge on the delegate queue so old packets precede the ack.
        while let command = readLine() {
            switch command {
            case "v+", "v-":
                guard plan.contains("v") else { fail("video_not_prepared") }
                videoQueue.sync {
                    video.stream = command == "v+" ? H264() : nil
                    send("ok " + command)
                }
            case "a+", "a-":
                guard plan.contains("a") else { fail("audio_not_prepared") }
                audioQueue.sync {
                    audio.enabled = command == "a+"
                    send("ok " + command)
                }
            default: fail("bad_command")
            }
        }
        session.stopRunning()
        exit(0)
    }
}
RunLoop.current.run()
