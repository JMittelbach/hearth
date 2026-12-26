// Kopernikus Dictation: speech to text on this Mac, for the chat's microphone button.
//
// dictation.py builds this into a small app bundle on first use and starts it through
// `open`, so macOS asks for the microphone and speech recognition in its own name. The
// words stay on the Mac whenever the language can be recognized on the device.
//
// It writes one JSON object per line to the file given with --out:
//   {"pid": n}                              first, so it can be stopped
//   {"state": "listening", "lang": ..., "on_device": bool}
//   {"partial": "text so far"} ...          while you speak
//   {"final": "the text"}                   after SIGTERM (stop) or a pause it ends on
//   {"error": "...", "code": "..."}         when it cannot listen
//   {"state": "done"}                       last
// SIGTERM or SIGINT stops listening and gives the final text. It ends by itself after
// five minutes, so a forgotten microphone does not listen forever.
import AVFoundation
import Foundation
import Speech

var outPath = ""
var lang = ""
var checkOnly = false
var it = CommandLine.arguments.dropFirst().makeIterator()
while let a = it.next() {
    switch a {
    case "--out": outPath = it.next() ?? ""
    case "--lang": lang = it.next() ?? ""
    case "--check": checkOnly = true
    default: break
    }
}

let out: FileHandle? = {
    guard !outPath.isEmpty else { return nil }
    FileManager.default.createFile(atPath: outPath, contents: nil,
                                   attributes: [.posixPermissions: 0o600])
    return FileHandle(forWritingAtPath: outPath)
}()

func emit(_ obj: [String: Any]) {
    guard let data = try? JSONSerialization.data(withJSONObject: obj) else { return }
    let line = data + Data([0x0A])
    if let h = out { h.write(line) } else { FileHandle.standardOutput.write(line) }
}

var finished = false
func finish(_ code: Int32) -> Never {
    if !finished {
        finished = true
        emit(["state": "done"])
        try? out?.synchronize()
    }
    exit(code)
}

emit(["pid": Int(getpid())])

let locale = lang.isEmpty ? Locale.current : Locale(identifier: lang)
guard let recognizer = SFSpeechRecognizer(locale: locale) ?? SFSpeechRecognizer() else {
    emit(["error": "Speech recognition is not available for \(locale.identifier).",
          "code": "language"])
    finish(1)
}

if checkOnly {
    emit(["speech": SFSpeechRecognizer.authorizationStatus().rawValue,
          "mic": AVCaptureDevice.authorizationStatus(for: .audio).rawValue,
          "on_device": recognizer.supportsOnDeviceRecognition,
          "lang": recognizer.locale.identifier])
    finish(0)
}

var stopper: (() -> Void)? = nil
var task: SFSpeechRecognitionTask? = nil
let engine = AVAudioEngine()

func listen() {
    guard recognizer.isAvailable else {
        emit(["error": "Speech recognition is not available right now.", "code": "unavailable"])
        finish(1)
    }
    let request = SFSpeechAudioBufferRecognitionRequest()
    request.shouldReportPartialResults = true
    if recognizer.supportsOnDeviceRecognition { request.requiresOnDeviceRecognition = true }
    if #available(macOS 13.0, *) { request.addsPunctuation = true }
    let input = engine.inputNode
    let format = input.outputFormat(forBus: 0)
    guard format.sampleRate > 0, format.channelCount > 0 else {
        emit(["error": "No microphone was found.", "code": "no_mic"])
        finish(1)
    }
    input.installTap(onBus: 0, bufferSize: 1024, format: format) { buffer, _ in
        request.append(buffer)
    }
    engine.prepare()
    do {
        try engine.start()
    } catch {
        emit(["error": "The microphone could not start: \(error.localizedDescription)",
              "code": "no_mic"])
        finish(1)
    }
    var text = ""
    var ending = false
    task = recognizer.recognitionTask(with: request) { result, error in
        if let r = result {
            text = r.bestTranscription.formattedString
            if r.isFinal {
                emit(["final": text])
                finish(0)
            }
            emit(["partial": text])
        } else if error != nil {
            // the end of the audio, silence or a cancel: what was heard so far is the text
            if ending || !text.isEmpty {
                emit(["final": text])
                finish(0)
            }
            emit(["error": error!.localizedDescription, "code": "recognition"])
            finish(1)
        }
    }
    emit(["state": "listening", "lang": recognizer.locale.identifier,
          "on_device": request.requiresOnDeviceRecognition])
    stopper = {
        if ending { return }
        ending = true
        engine.stop()
        input.removeTap(onBus: 0)
        request.endAudio()
        DispatchQueue.main.asyncAfter(deadline: .now() + 3) {   // no final result came
            emit(["final": text])
            finish(0)
        }
    }
    DispatchQueue.main.asyncAfter(deadline: .now() + 300) { stopper?() }
}

signal(SIGTERM, SIG_IGN)
signal(SIGINT, SIG_IGN)
let signals = [SIGTERM, SIGINT].map { sig -> DispatchSourceSignal in
    let src = DispatchSource.makeSignalSource(signal: sig, queue: .main)
    src.setEventHandler {
        if let stop = stopper { stop() } else { finish(0) }
    }
    src.resume()
    return src
}

SFSpeechRecognizer.requestAuthorization { status in
    DispatchQueue.main.async {
        guard status == .authorized else {
            emit(["error": "Kopernikus Dictation may not use speech recognition. Allow it in "
                  + "System Settings → Privacy & Security → Speech Recognition.",
                  "code": "speech_denied"])
            finish(1)
        }
        AVCaptureDevice.requestAccess(for: .audio) { granted in
            DispatchQueue.main.async {
                guard granted else {
                    emit(["error": "Kopernikus Dictation may not use the microphone. Allow it in "
                          + "System Settings → Privacy & Security → Microphone.",
                          "code": "mic_denied"])
                    finish(1)
                }
                listen()
            }
        }
    }
}

withExtendedLifetime(signals) { dispatchMain() }
