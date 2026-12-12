# Sound Manager by The Bakery

<img src="branding/bakery_logo.svg" alt="Sound Manager logo: a strawberry cake whose candles rise and fall like a sound wave" width="96" align="right">

Edit sounds on your PC and manage the ringtones, notification sounds, and alarm sounds on a
USB-connected Android phone, from both the desktop and the phone.

> **Status:** early development. The desktop app can download audio from YouTube, extract
> audio from videos, keep a local sound library, manage the phone's sound folders, set the
> default ringtone, notification, and alarm sounds, set per-contact ringtones, trim/fade
> sounds in a waveform editor, show every app's notification categories, back up and restore
> the phone's sounds, and install or update the phone app. The Android phone app lists, adds,
> edits, and deletes sounds and sets defaults and contact ringtones.

## Features

| | Feature | Where |
|---|---|---|
| ✅ | Detect the phone over USB (ADB) | Desktop |
| ✅ | Connect over Wi-Fi instead (wireless debugging: pair once with a code, then everything works without the cable) | Desktop |
| ✅ | Browse, upload, download, and delete files in `Ringtones/`, `Notifications/`, `Alarms/` | Desktop |
| ✅ | Extract audio from video files, keeping the original quality when possible | Desktop |
| ✅ | Download audio from YouTube and other video sites (progress, cancel, size/length limits) | Desktop |
| ✅ | Local sound library: preview, import by drag-and-drop, send to the phone | Desktop |
| ✅ | Add whole folders and zip files (dropped or picked), keeping their subfolders | Desktop |
| ✅ | Organize sounds in folders (up to 3 levels) on the PC and the phone; a library folder is mirrored on the phone | Both |
| ✅ | Waveform editor: trim, fade, volume, loudness normalize, preview, undo/redo | Desktop |
| ✅ | Set the default ringtone, notification, and alarm sounds (per SIM, with Undo) | Desktop |
| ✅ | Per-contact ringtones (search, batch apply, Undo) | Desktop |
| ✅ | Per-contact message sounds (guided: desktop opens the right screen on the phone) | Desktop + phone |
| ✅ | App sounds: every app's notification categories, the sound each plays, one click to open it on the phone | Desktop + phone |
| ✅ | Phone app: browse, preview, and set default sounds; per-contact ringtones | Phone app |
| ✅ | Phone app: add any audio or video file (or Share one to it from any app), edit a copy (trim, fade, volume, normalize), delete to trash | Phone app |
| ✅ | Phone app: add several sounds at once (pick files, a folder or a zip, Share them, or drag them in from another app in split screen), keeping their folders | Phone app |
| ✅ | Save (or send) and set as ringtone / notification / alarm in one step, always with a confirmation | Desktop + phone app |
| ✅ | Back up the phone's sounds, default sounds, and contact ringtones to one file; restore it to any phone (with Undo) | Desktop |
| ✅ | Install or update the phone app from the desktop (builds it from this repo if needed) | Desktop |

✅ done · 🧩 backend only · ⏳ planned

### A note on per-app notification sounds

Since Android 8, every app owns its notification categories ("channels"), such as a messaging
app's *Messages* vs. *Group messages*. Android does not let one app change another app's
category sounds. This project copies your sound into the phone's `Notifications/` folder (so it
appears in every sound picker) and then opens that exact category's settings page so you can
select it with one tap.

## Safety

- **Disconnects:** uploads go to a hidden temp file and are renamed into place only after the
  size checks out, so pulling the cable never leaves a broken or half-replaced sound. Downloads
  land as `.part` files first. Multi-setting changes (default sounds) are written in one command
  and journaled on the PC; if a disconnect interrupts one, it is rolled back when the phone
  reconnects, but only if it is genuinely half-written (a sound picked on the phone meanwhile
  is kept, and entries older than a day are dropped). Contact ringtone changes are single
  atomic writes. Only one copy of the app runs at a time, so two can't trip over each other's
  uploads or journal.
- **Replacing and deleting sounds:** Android gives a replaced file a new identity, and
  settings and contacts point at that identity. So deleting a sound first says which default
  sounds and contacts use it (they go back to the phone's default), and replacing one moves
  them over to the new file afterwards. If the phone drops midway, you're told which may now
  use the phone's default sound.
- **Scope:** the app only writes to the phone's three sound folders (and plain, visible
  subfolders of them, at most 3 levels deep), the sound settings, and
  contacts' ringtone field. Everything sent to the phone is validated and shell-quoted.
- **Downloads and imports:** only http(s) links, one video per link, size and length limits,
  partial downloads kept in a temp folder, ffmpeg inputs forced to local files, and phone file
  names sanitized before they are saved on Windows. Imports never overwrite library files.
- **Folders and zip files:** treated as untrusted. Zip entries are never extracted by their
  own paths: each sound is copied out, one at a time, under a cleaned name into a fresh temp
  folder, and deleted once it has been imported or uploaded. Entries with `..`, links,
  password-protected entries, zips inside zips, hidden files and `__MACOSX` are skipped; sizes
  are counted while unzipping (200 MB per sound, 4 GB in all, never trusting the zip's own
  figures), and a zip claiming more than 20,000 entries is refused before it is read. Folders
  are walked without following links or junctions, at most 10 levels and 20,000 entries.
  Folder and file names lose control, invisible and text-direction characters.
- **Privacy:** contact names stay in memory for display; phone numbers are never read. The
  one exception is a backup you choose to make: it includes the names of contacts that have
  their own ringtone (so they can be matched on a new phone), never their numbers. A pre-commit
  hook blocks emails, tokens, and anything in your local `.private-patterns` file.
- **Backups:** restoring treats the file as untrusted. Names, folders, sizes, and setting keys
  are checked; sounds only go into the three sound folders and never replace a different file
  with the same name; nothing changes until you've seen the plan and agreed. Every step is safe
  to repeat, so a restore cut short by a disconnect can simply be run again. Sounds a backup
  can't hold (names ending in a dot or with hidden text-direction characters, files over
  200 MB, more than 3 folders deep) are listed by name when it finishes, never silently left
  out.
- **Phone app installs:** `adb install -r` with the APK built from this repo. It never grants
  permissions or downgrades; if the phone's copy was signed elsewhere you're asked before it is
  uninstalled. Only the optimised, non-debuggable release build is signed with the permanent
  key; debug builds keep the usual per-computer debug key.
- **Wi-Fi:** uses Android's own wireless debugging, which is encrypted and only accepts PCs
  paired with the one-time code shown on the phone. Addresses are accepted only on the local
  network (typed or discovered), pairing codes are never logged, shown in errors, or put on
  a command line other programs could read (adb gets them on its input), and the phone's
  serial number (its USB name, and part of its network name) is never displayed. Undo and the
  disconnect journal follow the phone itself, so switching between USB and Wi-Fi, or Wi-Fi
  dropping mid-change, is handled the same way as pulling the cable. Use it on a network you
  trust, and turn Wireless debugging off when you're done.
- **Shared files (phone app):** only content links the sending app actually granted access to,
  never `file://` links or this app's own providers; unedited copies are checked again before
  they're saved.
- **Adding several sounds (phone app):** names from a folder or zip are cleaned (no control or
  text-direction characters, no leading dots, no `..`) and only ever used as MediaStore names,
  never as paths. Zips inside zips aren't opened; at most 2000 sounds, 200 MB each and 4 GB in
  all per import (counted from the real data, never the sizes a zip claims). Each sound is
  checked to be playable before it becomes visible, and Cancel never leaves a half-written file.

## TODO

Roughly in build order. Check items off as they land.

### Milestone 1: Desktop basics
- [x] Detect the phone over ADB and show its state (ready / unauthorized)
- [x] Browse, upload, download, and delete files in `Ringtones/`, `Notifications/`, `Alarms/`
- [x] Desktop and Start Menu shortcuts with an app icon
- [x] Set a phone sound as the default ringtone, notification, or alarm from the desktop
      (per SIM on dual-SIM phones, with Undo)
- [x] Show which sound is currently the default in each tab
- [x] Changing a default takes a menu pick plus a confirmation (no accidental one-click changes)
- [x] Drag and drop files from Explorer onto a tab to upload them (asks before replacing)
- [x] Upload or drop whole folders and zip files: each becomes a folder of the same name
      (a zip holding one top folder uses that folder), subfolders kept up to 3 levels deep,
      deeper ones merged; anything that isn't audio is listed and skipped
- [x] Run ADB calls in a background thread so the UI never freezes
- [x] Auto-detect the phone being plugged in, unplugged, or authorized
- [x] Show the phone's own name (Settings > About phone) instead of its model code

### Milestone 2: Contacts
- [x] Contacts tab: search contacts and show each one's custom ringtone
      (ADB already has contacts access, so no companion app needed)
- [x] Set or clear a contact's ringtone (`custom_ringtone`), for one or many contacts, with
      confirmation and Undo
- [x] Per-contact message sound: pick a sound from `Notifications/`, then the desktop opens
      Settings > Conversations on the phone and says exactly what to tap (Android masks
      conversation IDs from ADB, so the final pick happens on the phone)
- [ ] Companion app: jump straight to one conversation's sound setting (needs the conversation ID,
      which only an on-phone notification listener can see)
- [x] Never read phone numbers; never write contact names to logs, files, or the repo (only a
      backup you choose to make holds them, to match contacts on a new phone)

### Milestone 3: Import
- [x] Import tab: paste a YouTube URL and download the audio, with a progress bar and Cancel
      (http(s) only, one video per link, max 1 hour / 200 MB)
- [x] Import from a local video or audio file (extract audio; copy without re-encoding when possible)
- [x] Local library folder (`%USERPROFILE%\Music\Android Sound Manager`) shown as its own tab,
      with preview playback, drag-and-drop import, Recycle Bin delete, and "Send to phone"
- [x] Import whole folders and zip files into the library (videos inside have their audio
      taken out), keeping their subfolders
- [x] Folders: filter by folder, make folders and move sounds between them in the library;
      sounds sent to the phone land in the folder of the same name, and the phone tabs,
      contacts, backups and the phone app all see subfolders
- [x] Nested folders: picking a folder in a filter also shows the folders inside it, and the
      phone app shows folders as a tree
- [x] Keep yt-dlp up to date ("Update downloader" button; Dependabot also proposes updates)

### Milestone 4: Editor
- [x] Waveform view with draggable start/end markers (Shift+drag slides the selection)
- [x] Preview playback of the edit, including fades and volume (Space to play/stop; a selection
      longer than 3 minutes previews its first 3 minutes)
- [x] Fade in/out, volume, and loudness-normalize controls (saved sounds keep the source's
      sample rate, at most 48 kHz, so every phone plays them)
- [x] Save as `.m4a` / `.mp3` / `.ogg` into the library (originals are never changed)
- [x] Undo/redo for edits (Ctrl+Z / Ctrl+Y)
- [ ] Zoom in on the waveform for precise edits in long files
- [x] "Save and set as ringtone / notification / alarm" in one step (desktop editor, library
      "Send and set as", and the phone editor), always confirmed first

### Milestone 5: Android companion app
- [x] Create the Kotlin + Jetpack Compose project in `android/`
- [x] Build, lint, and install it on the phone (also built and linted in CI)
- [x] Sound library screen with a two-pane layout for the Fold's inner screen
- [x] Set default ringtone / notification / alarm (`WRITE_SETTINGS` special access)
- [x] Per-contact ringtones on the phone itself (`ContactsContract.Contacts.CUSTOM_RINGTONE`)
- [x] Hands-on check of the main screens on the Fold (inner and cover screens)
- [x] Add sounds from any audio or video file on the phone (saved crash-safe: hidden until complete)
- [x] On-phone editor: waveform, trim, fade in/out, volume or normalize, preview; saves a copy
  using the phone's own decoders and AAC encoder (device tests run the real codecs)
- [x] Delete a sound to the phone's trash (recoverable for 30 days)
- [x] Share an audio or video file from any app (Files, Gallery, Downloads…) straight into the editor
- [x] Add several sounds at once: several files, a whole folder or a zip (keeps their folders,
  up to 3 levels), from the Add sound menu, Share, or drag and drop in split screen
- ~~App sounds on the phone itself~~ Not possible: Android only shows other apps' notification
  categories over USB (the desktop's App sounds tab), never to another app
- [ ] Local socket server so the desktop can drive it via `adb forward`

### Milestone 6: Desktop + phone together
- [x] Desktop App sounds tab: every app's notification categories with their current sound;
  opens the exact category's settings on the phone (Android doesn't let other apps change it)
- [x] Install or update the phone app from the desktop: shows the phone's version, builds the
      APK from this repo when the source changed (low priority, no Gradle daemon left running),
      then `adb install -r`
- [x] Back up the phone's sounds, defaults, and contact ringtones to one `.zip`; restore it to the
      same or a new phone (contacts matched by name, nothing replaced, safe to re-run, Undo)
- [x] Permanent signing key for the phone app, kept outside the repo
      (`scripts\make_signing_key.ps1`); the desktop installs the optimised release build
- [x] Wireless ADB pairing as an alternative to USB

### Later / maybe
- [ ] Share a YouTube link to the phone app to queue it; the desktop downloads it and sends it
      over the next time the phone is plugged in (keeps the phone app offline)
- [ ] Investigate `NotificationListenerService.updateNotificationChannel` (companion-device
      loophole) for setting other apps' notification sounds directly
- [ ] Standalone `.exe` build with PyInstaller for sharing
- [x] CI: lint, tests, and secret scanning (gitleaks) on GitHub Actions; Dependabot updates

## Requirements

- Windows 10/11
- Python 3.13
- [Android SDK Platform-Tools](https://developer.android.com/tools/releases/platform-tools) (`adb`)
- [FFmpeg](https://ffmpeg.org/) (`ffmpeg` and `ffprobe`)
- [Node.js](https://nodejs.org/) 22+, which yt-dlp needs as its JavaScript runtime for YouTube

Most of these can be installed with winget:

```powershell
winget install -e --source winget --id Python.Python.3.13
winget install -e --source winget --id Gyan.FFmpeg
winget install -e --source winget --id OpenJS.NodeJS.LTS
```

If winget's `Google.PlatformTools` package fails its hash check (it often does, because Google
updates the file in place), download Platform-Tools from the link above and unzip it to
`%LOCALAPPDATA%\Android\Sdk\platform-tools`.

## Phone setup (one time)

1. **Settings → About phone → Software information** → tap **Build number** 7 times.
2. **Settings → Developer options** → turn on **USB debugging**.
3. **Samsung only:** **Settings → Security and privacy → Auto Blocker** → turn it off, or turn
   off its **Block commands by USB cable** option. Otherwise ADB is silently blocked.
4. Connect the USB cable, unlock the phone, and tap **Allow** on the *Allow USB debugging?*
   prompt (tick *Always allow from this computer*).

**Over Wi-Fi instead (Android 11+, optional):** on the phone open **Developer options →
Wireless debugging**, turn it on, and tap **Pair device with pairing code**. In the desktop app
click **Wi-Fi…**, type the 6-digit code, and press **Connect**. Pairing is needed once per PC;
after that, turn Wireless debugging on and press **Connect** with the code left empty. If the
phone and PC are both connected by cable and Wi-Fi, the app uses the cable.

## Getting started

```powershell
powershell -ExecutionPolicy Bypass -File scripts\setup.ps1   # creates .venv, installs deps
.venv\Scripts\python -m soundmanager                          # launch the desktop app
.venv\Scripts\python -m pytest                                # run tests
.venv\Scripts\ruff check .                                    # lint
```

### Desktop and Start Menu shortcuts

```powershell
powershell -ExecutionPolicy Bypass -File scripts\install_shortcuts.ps1           # create
powershell -ExecutionPolicy Bypass -File scripts\install_shortcuts.ps1 -Remove   # remove
```

The shortcuts open the app without a console window, straight from this repo's `.venv`, so code
changes apply the next time you open it. To pin it, open it from the Start Menu and choose
**Pin to taskbar** from its taskbar icon. Errors are logged to
`%LOCALAPPDATA%\AndroidSoundManager\app.log` (kept under 1 MB, plus the 3 previous logs), and the
library's sound lengths are remembered in `durations.json` next to it (so the list opens without
re-reading every file).

Closing the window while something is still running (a restore, an upload, a download, a phone
app build) asks first. The work then stops after the step it's on, so the phone is never left
half-changed, and nothing keeps running in the background once the window is gone. ffmpeg and
Gradle runs have time limits and are stopped together with everything they started.

Any external tool can be pointed at a specific executable with an environment variable, for
example `SOUNDMANAGER_ADB`, `SOUNDMANAGER_FFMPEG`, `SOUNDMANAGER_FFPROBE`, or `SOUNDMANAGER_NODE`.

### Phone app signing key (one time)

```powershell
powershell -ExecutionPolicy Bypass -File scripts\make_signing_key.ps1
```

This creates the key that signs the phone app in `%USERPROFILE%\.soundmanager\signing`
(outside the repo; never commit it). With it, the desktop's **Install/Update phone app** button
builds the optimised release version, and updates keep installing over each other from any PC
that has a copy of that folder. **Back the folder up somewhere private**: if it's lost, the phone
app has to be uninstalled once before a newly signed version can be installed. Without a key,
the desktop installs the debug build instead.

## Project layout

```
src/soundmanager/
  adb.py          Device discovery and file transfer over ADB
  phone_sounds.py Read and set default ringtone / notification / alarm sounds
  phone_contacts.py  Read and set per-contact ringtones
  sound_links.py  What uses a sound file; keeps it working when the file is replaced
  backup.py       Back up and restore the phone's sounds and sound settings
  companion.py    Build and install the phone app from android/
  journal.py      Write-ahead journal that repairs changes interrupted by a disconnect
  audio.py        ffmpeg-based extraction and editing
  library.py      Local sound library (import, list, remembered sound lengths)
  incoming.py     Dropped or picked folders and zip files: safe unzipping and limits
  youtube.py      yt-dlp audio downloads with safety limits
  tools.py        Locates adb / ffmpeg / ffprobe / node
  procs.py        Runs ffmpeg / Gradle with time limits; stops them on cancel or exit
  ui/             PySide6 (Qt) desktop interface (tabs, editor, waveform, task runner)
  assets/         App icon (generated by scripts/make_icon.py)
android/          Companion Android app (Kotlin + Jetpack Compose)
branding/         Logo artwork (SVG master for all icons)
scripts/          Setup, shortcut installer, icon generator
tests/            pytest suite
```

## Legal

Only download or use audio you have the rights to. Downloading from YouTube may be against
YouTube's Terms of Service unless the content's owner allows it.

## License

Copyright © 2026 Chase Choi. **All rights reserved.** The source is publicly visible for viewing
only. No permission is granted to use, copy, modify, or distribute it. See [LICENSE](LICENSE).
