// Draws the app icon: a green chat bubble holding a music note. Usage: swift icon.swift size file.png
import Cocoa

let size = Int(CommandLine.arguments[1])!
let image = NSBitmapImageRep(bitmapDataPlanes: nil, pixelsWide: size, pixelsHigh: size, bitsPerSample: 8,
                             samplesPerPixel: 4, hasAlpha: true, isPlanar: false,
                             colorSpaceName: .deviceRGB, bytesPerRow: 0, bitsPerPixel: 0)!
NSGraphicsContext.current = NSGraphicsContext(bitmapImageRep: image)
let scale = NSAffineTransform()
scale.scale(by: CGFloat(size) / 1024)
scale.concat()

func colour(_ hex: Int) -> NSColor {
    NSColor(srgbRed: CGFloat(hex >> 16) / 255, green: CGFloat(hex >> 8 & 255) / 255, blue: CGFloat(hex & 255) / 255, alpha: 1)
}
func oval(_ x: CGFloat, _ y: CGFloat, _ w: CGFloat, _ h: CGFloat) { NSBezierPath(ovalIn: NSRect(x: x, y: y, width: w, height: h)).fill() }

// The rounded square, inset the way Mac icons are
NSGradient(starting: colour(0x121212), ending: colour(0x2a2a2a))!
    .draw(in: NSBezierPath(roundedRect: NSRect(x: 100, y: 100, width: 824, height: 824), xRadius: 185, yRadius: 185), angle: 90)

// Chat bubble and its tail
colour(0x1ed760).setFill()
NSBezierPath(roundedRect: NSRect(x: 232, y: 300, width: 560, height: 480), xRadius: 190, yRadius: 190).fill()
let tail = NSBezierPath()
tail.move(to: NSPoint(x: 300, y: 420))
tail.line(to: NSPoint(x: 262, y: 222))
tail.line(to: NSPoint(x: 460, y: 320))
tail.close()
tail.fill()

// Two joined notes
colour(0x121212).setFill()
oval(352, 408, 130, 104)
oval(560, 446, 130, 104)
NSBezierPath(rect: NSRect(x: 444, y: 460, width: 38, height: 210)).fill()
NSBezierPath(rect: NSRect(x: 652, y: 498, width: 38, height: 210)).fill()
let beam = NSBezierPath()
beam.move(to: NSPoint(x: 444, y: 670))
beam.line(to: NSPoint(x: 690, y: 715))
beam.line(to: NSPoint(x: 690, y: 650))
beam.line(to: NSPoint(x: 444, y: 605))
beam.close()
beam.fill()

try! image.representation(using: .png, properties: [:])!.write(to: URL(fileURLWithPath: CommandLine.arguments[2]))
