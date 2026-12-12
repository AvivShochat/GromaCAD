# .groma files on macOS: what the mac-support branch needs

Written on the project-format branch for whoever owns the macOS `.app` wrapper (mac-support). Nothing here was
changed in the mac worktree. Windows (Groma.vbs, HKCU) and Linux (engine/fileassoc.py, xdg) are done on
project-format.

## 1. Info.plist of GromaCAD.app

Declare the type (GromaCAD owns it, so *exported*) and say the app opens it:

```xml
<key>UTExportedTypeDeclarations</key>
<array>
  <dict>
    <key>UTTypeIdentifier</key>        <string>com.gromacad.project</string>
    <key>UTTypeDescription</key>       <string>GromaCAD project</string>
    <key>UTTypeConformsTo</key>        <array><string>public.zip-archive</string><string>public.data</string></array>
    <key>UTTypeIconFile</key>          <string>groma-document.icns</string>
    <key>UTTypeTagSpecification</key>
    <dict>
      <key>public.filename-extension</key> <array><string>groma</string></array>
      <key>public.mime-type</key>          <array><string>application/vnd.gromacad.project+zip</string></array>
    </dict>
  </dict>
  <dict>
    <key>UTTypeIdentifier</key>        <string>com.gromacad.results</string>
    <key>UTTypeDescription</key>       <string>GromaCAD simulation results</string>
    <key>UTTypeConformsTo</key>        <array><string>public.zip-archive</string><string>public.data</string></array>
    <key>UTTypeTagSpecification</key>
    <dict>
      <key>public.filename-extension</key> <array><string>gromaresults</string></array>
      <key>public.mime-type</key>          <array><string>application/vnd.gromacad.results+zip</string></array>
    </dict>
  </dict>
</array>

<key>CFBundleDocumentTypes</key>
<array>
  <dict>
    <key>CFBundleTypeName</key>            <string>GromaCAD project</string>
    <key>CFBundleTypeRole</key>            <string>Editor</string>
    <key>LSHandlerRank</key>               <string>Owner</string>
    <key>LSItemContentTypes</key>          <array><string>com.gromacad.project</string></array>
    <key>CFBundleTypeIconFile</key>        <string>groma-document.icns</string>
  </dict>
</array>
```

Bundle id: use whatever mac-support already set (e.g. `com.gromacad.app`); the type ids above don't depend on it.
Launch Services picks the declarations up when the app is first opened from its final place (or run
`/System/Library/Frameworks/CoreServices.framework/Frameworks/LaunchServices.framework/Support/lsregister -f GromaCAD.app`).

## 2. The file path reaches the app as an Apple Event, not as argv

Double-clicking a file does **not** start `Contents/MacOS/<exe> <path>`: macOS sends an "open documents" Apple Event
(`odoc`) to the app, also when it is already running. A plain shell script as the bundle executable never sees the
path. Options, simplest first:

- **AppleScript applet** as the bundle (`osacompile -o GromaCAD.app launcher.applescript`):
  ```applescript
  on run
      do shell script quoted form of (POSIX path of (path to me)) & "Contents/Resources/gromacad > /dev/null 2>&1 &"
  end run
  on open theFiles
      repeat with f in theFiles
          do shell script quoted form of (POSIX path of (path to me)) & "Contents/Resources/gromacad " & ¬
              quoted form of (POSIX path of f) & " > /dev/null 2>&1 &"
      end repeat
  end open
  ```
  (then add the Info.plist keys above to the applet's Info.plist; `Contents/Resources/gromacad` is a copy or symlink
  of `scripts/gromacad`, or a one-line script that runs it from the install folder).
- A small Swift launcher implementing `application(_:open:)` that does the same.

## 3. What the launcher does with the path (already on project-format)

`scripts/gromacad <path>` starts the engine if it isn't running, then `POST /api/project/launch {"path": ...}`.
The engine answers `{"window_open": true|false}`. With a window open, the window opens the file (it polls
`/api/ui/poll`, which hands over `open_project`) and the launcher exits; otherwise the launcher opens the window,
which opens the file on its first poll. On macOS the launcher could also bring the window forward, e.g.
`osascript -e 'tell application "Google Chrome" to activate'` (the app window is a Chrome `--app` window), marked
`# MAC` in scripts/gromacad for the mac thread to fill in.
