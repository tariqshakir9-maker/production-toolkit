// Lists the windows an app has on screen, biggest first: "<window number> <width>x<height> <title>".
// usage: swift app/mac/windows.swift Scriptline      (used by shots.sh to photograph one window)
import CoreGraphics
import Foundation

let owner = CommandLine.arguments.count > 1 ? CommandLine.arguments[1] : "Scriptline"
let all = CGWindowListCopyWindowInfo([.optionOnScreenOnly, .excludeDesktopElements], kCGNullWindowID) as? [[String: Any]] ?? []
var found: [(Int, Int, Int, String)] = []
for w in all {
    guard (w[kCGWindowOwnerName as String] as? String) == owner,
          (w[kCGWindowLayer as String] as? Int) == 0,
          let b = w[kCGWindowBounds as String] as? [String: Any],
          let n = w[kCGWindowNumber as String] as? Int else { continue }
    let width = Int((b["Width"] as? Double) ?? 0), height = Int((b["Height"] as? Double) ?? 0)
    if width < 200 || height < 120 { continue }
    found.append((n, width, height, (w[kCGWindowName as String] as? String) ?? ""))
}
for f in found.sorted(by: { $0.1 * $0.2 > $1.1 * $1.2 }) {
    print("\(f.0) \(f.1)x\(f.2) \(f.3)")
}
