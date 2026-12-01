# Create the phone app's permanent signing key, OUTSIDE the repository.
#
#   powershell -ExecutionPolicy Bypass -File scripts\make_signing_key.ps1
#
# Writes %USERPROFILE%\.soundmanager\signing\release.jks and keystore.properties (with a random
# password). android/app/build.gradle.kts picks them up automatically, so every build, on any
# PC that has a copy of this folder, is signed with the same key and installs as an update.
#
# Keep a copy of that folder somewhere private (e.g. a password manager or an encrypted USB
# stick). If it is lost, the phone app must be uninstalled once before a newly signed build can
# be installed. Never commit it: anyone with it could sign an "update" to the app.

$ErrorActionPreference = 'Stop'
$dir = Join-Path $env:USERPROFILE '.soundmanager\signing'
$keystore = Join-Path $dir 'release.jks'
$props = Join-Path $dir 'keystore.properties'

if ((Test-Path $keystore) -or (Test-Path $props)) {
    Write-Host "A signing key already exists in $dir - leaving it alone."
    exit 0
}

$javaHome = if ($env:JAVA_HOME) { $env:JAVA_HOME } else { Join-Path $env:ProgramFiles 'Android\Android Studio\jbr' }
$keytool = Join-Path $javaHome 'bin\keytool.exe'
if (-not (Test-Path $keytool)) { throw "keytool not found. Install Android Studio or set JAVA_HOME." }

New-Item -ItemType Directory -Force $dir | Out-Null

# 32 random bytes as URL-safe base64: a strong password with no characters that need escaping.
$bytes = New-Object byte[] 32
[System.Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($bytes)
$password = [Convert]::ToBase64String($bytes).TrimEnd('=').Replace('+', '-').Replace('/', '_')

# Passed through an environment variable so it never appears on a command line.
$env:SOUNDMANAGER_KEY_PASSWORD = $password
try {
    & $keytool -genkeypair -keystore $keystore -storetype PKCS12 -alias soundmanager `
        -keyalg RSA -keysize 3072 -validity 36500 `
        -dname 'CN=Sound Manager by The Bakery' `
        -storepass:env SOUNDMANAGER_KEY_PASSWORD -keypass:env SOUNDMANAGER_KEY_PASSWORD | Out-Null
    if ($LASTEXITCODE -ne 0) { throw "keytool failed ($LASTEXITCODE)" }
} finally {
    Remove-Item Env:SOUNDMANAGER_KEY_PASSWORD -ErrorAction SilentlyContinue
}

$text = @"
# Signing key for the Sound Manager phone app. PRIVATE: never commit or share this folder.
storeFile=release.jks
storePassword=$password
keyAlias=soundmanager
keyPassword=$password
"@
[IO.File]::WriteAllText($props, $text, (New-Object Text.UTF8Encoding($false)))

Write-Host "Created the signing key in $dir"
Write-Host "Back that folder up somewhere private. Builds now use it automatically."
