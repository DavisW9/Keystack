import Foundation
import Vision
import ImageIO

guard CommandLine.arguments.count == 2,
      let source = CGImageSourceCreateWithURL(URL(fileURLWithPath: CommandLine.arguments[1]) as CFURL, nil),
      let image = CGImageSourceCreateImageAtIndex(source, 0, nil) else {
    fatalError("Provide a readable PNG path")
}
let request = VNDetectBarcodesRequest()
request.symbologies = [.qr]
request.usesCPUOnly = true
try VNImageRequestHandler(cgImage: image).perform([request])
guard let value = request.results?.first?.payloadStringValue else {
    fatalError("No QR code was decoded")
}
print(value)
