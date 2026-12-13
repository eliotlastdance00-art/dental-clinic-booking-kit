// Screenshot a page with macOS WebKit (no browser install needed).
//
//   osascript -l JavaScript scripts/screenshot_macos.js URL OUT.png [WIDTH=1280] [MAX_HEIGHT] [JS_BEFORE] [JS_PROBE]
//
// JS_BEFORE runs after the page loads (click a button, scroll, ...). JS_PROBE is evaluated at the end and printed.
// Example:
//   python3 -m http.server 8765 -d _site &
//   osascript -l JavaScript scripts/screenshot_macos.js http://127.0.0.1:8765/?lang=tk docs/screenshots/mobile.png 390 844
// Note: position:fixed elements are not captured in the snapshot.
ObjC.import('Cocoa'); ObjC.import('WebKit');
function run(argv) {
  var url = argv[0], out = argv[1], W = parseInt(argv[2] || "1280", 10);
  var maxH = argv[3] ? parseInt(argv[3], 10) : 14000, before = argv[4], probe = argv[5];
  $.NSApplication.sharedApplication;
  var wv = $.WKWebView.alloc.initWithFrameConfiguration($.NSMakeRect(0, 0, W, 900), $.WKWebViewConfiguration.alloc.init);
  var win = $.NSWindow.alloc.initWithContentRectStyleMaskBackingDefer($.NSMakeRect(0, 0, W, 900), 0, 2, false);
  win.contentView = wv;
  function spin(sec) { $.NSRunLoop.currentRunLoop.runUntilDate($.NSDate.dateWithTimeIntervalSinceNow(sec)); }
  function evaluate(js) {
    var res = null, done = false;
    wv.evaluateJavaScriptCompletionHandler(js, function (r, e) { res = r ? ObjC.unwrap(r) : null; done = true; });
    for (var i = 0; i < 30 && !done; i++) spin(0.1);
    return res;
  }
  wv.loadRequest($.NSURLRequest.requestWithURL($.NSURL.URLWithString(url)));
  spin(3);
  if (before) { evaluate(before + ";1"); spin(0.8); }
  var H = Math.min(evaluate("document.documentElement.scrollHeight") || 900, maxH);
  win.setContentSize($.NSMakeSize(W, H)); wv.setFrame($.NSMakeRect(0, 0, W, H));
  spin(1.5);
  var saved = false;
  var cfg = $.WKSnapshotConfiguration.alloc.init; cfg.rect = $.NSMakeRect(0, 0, W, H);
  wv.takeSnapshotWithConfigurationCompletionHandler(cfg, function (img, err) {
    var rep = $.NSBitmapImageRep.imageRepWithData(img.TIFFRepresentation);
    rep.representationUsingTypeProperties($.NSBitmapImageFileTypePNG, $()).writeToFileAtomically(out, true);
    saved = true;
  });
  for (var j = 0; j < 50 && !saved; j++) spin(0.2);
  var p = probe ? " | probe: " + evaluate(probe) : "";
  return (saved ? "saved " + out + " (" + W + "x" + H + ")" : "failed") + p;
}
