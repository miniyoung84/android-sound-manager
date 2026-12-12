# Sound Manager by The Bakery: Android app

Kotlin + Jetpack Compose app that manages sounds on the phone itself.

## What it does (first version)

- **Ringtones / Notifications / Alarms tabs:** the section's name as a large title (with how
  many sounds it holds), then the sounds as one grouped list: preview each with its play
  button, and the current default says "Current". Sounds in subfolders sit under folder rows
  you tap to open or close; folders inside folders nest the same way, and a closed folder
  holding the current default says so.
- **A sound's page:** its waveform, one play button, length and size, then "Set as …" and
  "Edit a copy", and Delete on its own at the bottom.
- **Set as default:** tap it, then confirm. The first time, Android asks you to allow
  "Modify system settings" (the app explains why first).
- **Add (+)** at the top, with a menu:
  - *One sound (open in editor)*: pick an audio or video file and edit a copy before saving.
  - *Several sounds*, *A folder*, *A zip file*: saved straight into the sound folders. A dialog
    first says how many sounds were found and which files are skipped (and why), and lets you
    pick Ringtones / Notifications / Alarms and an optional folder (e.g. `Games/Zelda`). Then
    "Adding 5 of 40…" with Cancel; at the end a short note (or, if anything was skipped, the
    list), and the folder that got them opens.
  - A picked folder becomes a subfolder with its name, keeping the folders inside. A zip does
    the same with the zip's name, or with its one top folder if everything is inside one.
    Loose files go straight into the chosen folder. At most 3 folder levels in all; deeper
    ones are merged into the third.
  - Only mp3, ogg/oga/opus, m4a, aac, wav, flac, amr and midi files are added. Hidden files,
    `__MACOSX`, videos (use *One sound* to take their audio out) and zips inside zips are
    skipped. At most 2000 sounds, 200 MB per file and 4 GB per import.
- **Share** one audio or video file to the app to edit it, or several audio files or a zip to
  add them all. In split screen you can also **drag** sound files or a zip from another app
  onto the list.
- **Contacts tab:** search contacts, pick a ringtone for one (preview while choosing), confirm,
  and undo (from the note that appears, or "Undo last change"). A contact whose ringtone isn't
  one of the listed sounds keeps it ("Keep current ringtone") until you pick another. "Open
  conversation settings" opens Settings > Conversations for message sounds.
- **Permissions:** if you've told Android not to ask again, the "Allow access" button becomes
  "Open settings", and the app picks up the change when you come back.
- **Fold layout:** on the inner screen (600 dp and wider) a side navigation rail plus list and
  details side by side; on the cover screen a bottom navigation bar and one pane at a time.
- **Look:** neutral grouped lists (light gray and white, or black and near-black in dark mode)
  with one caramel accent for the selected tab, the main button, what's playing, the waveform
  and the word "Current". Things that went well are told in a short note at the bottom, not a
  dialog. The cake logo is the launcher icon (adaptive and themed) and sits on the wide
  navigation rail.

## Privacy and security

- **No internet permission.** The app cannot send anything off the phone.
- Contacts: only names and the ringtone field are read; phone numbers never are.
- Backups and device-to-device transfer of app data are disabled.
- Only the launcher activity (and its Share target) is exported; nothing else is reachable by
  other apps. Shared and dropped files must be `content://` links the other app granted access
  to; `file://` links and this app's own providers are refused.
- Files added in bulk are untrusted: folder and file names from a folder or zip are cleaned
  (control and text-direction characters, leading dots, `.`/`..`) and only used as MediaStore
  names, never as paths. Sizes are counted from the real data. Each file stays hidden
  ("pending") until it's fully written and checked to be playable; anything that fails or is
  cancelled is removed. No lasting access is kept to picked folders.
- Release signing keys are supplied locally and are gitignored, never committed.

## Building

Requires Android Studio (`winget install -e --id Google.AndroidStudio --source winget`).

From the command line (uses Android Studio's bundled Java):

```powershell
$env:JAVA_HOME = "$env:ProgramFiles\Android\Android Studio\jbr"
cd android
.\gradlew.bat assembleDebug          # build
adb install -r app\build\outputs\apk\debug\app-debug.apk
.\gradlew.bat --stop                 # free the Gradle daemon's memory
```

Or open the `android/` folder in Android Studio and press Run. The Gradle wrapper download is
pinned by SHA-256, and CI validates `gradle-wrapper.jar` against official Gradle releases.

Behind antivirus HTTPS scanning (e.g. Avast), Java won't trust the scanner's certificate. Point
Gradle at a trust store containing Java's CAs plus the antivirus root in
`%USERPROFILE%\.gradle\gradle.properties` (`systemProp.javax.net.ssl.trustStore=...`); never
disable certificate checks.

Target: Galaxy Z Fold7 (One UI 9 / Android 17, SDK 37). Minimum SDK 26 (Android 8).

## Planned

- Notification listener that learns conversation IDs so a contact's message sound opens in
  one tap (Android hides these IDs from ADB).
- Local socket server so the desktop app can drive the phone app over `adb forward`.
- On-phone trimming (Media3 Transformer).
