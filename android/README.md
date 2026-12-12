# Sound Manager by The Bakery: Android app

Kotlin + Jetpack Compose app that manages sounds on the phone itself.

## What it does (first version)

- **Ringtones / Notifications / Alarms tabs:** list the sounds in each folder, preview them, and
  see which one is the current default (★). Sounds in subfolders are grouped under folder
  rows you tap to open or close; folders inside folders nest the same way, and a folder holding
  the current default is marked.
- **Set as default:** button, then a confirmation. The first time, Android asks you to allow
  "Modify system settings" (the app explains why first).
- **Contacts tab:** search contacts, pick a ringtone for one (preview while choosing), confirm,
  and undo. A contact whose ringtone isn't one of the listed sounds keeps it ("Keep current
  ringtone") until you pick another. A "Message sound" button opens Settings > Conversations.
- **Permissions:** if you've told Android not to ask again, the "Allow access" button becomes
  "Open settings", and the app picks up the change when you come back.
- **Fold layout:** on the inner screen (600 dp and wider) a side navigation rail plus list and
  details side by side; on the cover screen a bottom navigation bar and one pane at a time.
- **Look:** The Bakery palette (golden crust, cream, cocoa, strawberry) in light and dark mode,
  rounded cards, and the loaf-and-sound-wave logo (adaptive and themed launcher icons).

## Privacy and security

- **No internet permission.** The app cannot send anything off the phone.
- Contacts: only names and the ringtone field are read; phone numbers never are.
- Backups and device-to-device transfer of app data are disabled.
- Only the launcher activity is exported; nothing else is reachable by other apps.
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
