import Foundation
import Vision
import AppKit
import CoreImage

func matte(_ inputURL: URL, _ outputURL: URL) throws {
    guard let nsImage = NSImage(contentsOf: inputURL),
          let tiff = nsImage.tiffRepresentation,
          let rep = NSBitmapImageRep(data: tiff),
          let cgImage = rep.cgImage else {
        throw NSError(domain: "matte", code: 1,
                      userInfo: [NSLocalizedDescriptionKey: "cannot load \(inputURL.path)"])
    }
    let request = VNGenerateForegroundInstanceMaskRequest()
    let handler = VNImageRequestHandler(cgImage: cgImage, options: [:])
    try handler.perform([request])
    guard let result = request.results?.first else {
        throw NSError(domain: "matte", code: 2,
                      userInfo: [NSLocalizedDescriptionKey: "no foreground in \(inputURL.path)"])
    }
    let pixelBuffer = try result.generateMaskedImage(
        ofInstances: result.allInstances,
        from: handler,
        croppedToInstancesExtent: false)
    let ciImage = CIImage(cvPixelBuffer: pixelBuffer)
    let context = CIContext()
    guard let outCG = context.createCGImage(ciImage, from: ciImage.extent) else {
        throw NSError(domain: "matte", code: 3,
                      userInfo: [NSLocalizedDescriptionKey: "cannot render \(inputURL.path)"])
    }
    let outRep = NSBitmapImageRep(cgImage: outCG)
    guard let png = outRep.representation(using: .png, properties: [:]) else {
        throw NSError(domain: "matte", code: 4,
                      userInfo: [NSLocalizedDescriptionKey: "cannot encode \(inputURL.path)"])
    }
    try png.write(to: outputURL)
}

let args = CommandLine.arguments
guard args.count >= 3 else {
    fputs("usage: matte <input.png|dir> <output.png|dir>\n", stderr)
    exit(2)
}
let inputURL = URL(fileURLWithPath: args[1])
let outputURL = URL(fileURLWithPath: args[2])
let fm = FileManager.default
var isDir: ObjCBool = false
if fm.fileExists(atPath: inputURL.path, isDirectory: &isDir), isDir.boolValue {
    try? fm.createDirectory(at: outputURL, withIntermediateDirectories: true)
    let files = try fm.contentsOfDirectory(at: inputURL,
                                           includingPropertiesForKeys: nil)
        .filter { $0.pathExtension.lowercased() == "png" }
        .sorted { $0.lastPathComponent < $1.lastPathComponent }
    var ok = 0
    for file in files {
        let out = outputURL.appendingPathComponent(file.lastPathComponent)
        do {
            try matte(file, out)
            ok += 1
            if ok % 20 == 0 { print("matte \(ok)/\(files.count)") }
        } catch {
            fputs("skip \(file.lastPathComponent): \(error.localizedDescription)\n", stderr)
        }
    }
    print("done \(ok)/\(files.count)")
} else {
    do {
        try matte(inputURL, outputURL)
        print("ok \(outputURL.path)")
    } catch {
        fputs("vision error: \(error)\n", stderr)
        exit(6)
    }
}
