# 2. Building the Android app (APK)

You need a Windows (or Mac/Linux) PC with Flutter and the Android SDK. All commands below are for
Windows PowerShell; the folder `Noyyal\App` is the one that came in this package.

The app's Android package name is **`com.example.noyyal`** and its visible name is **Noyyal**.

## 0. One-time PC setup (skip what you already did)

1. Install Flutter (flutter.dev, "Install", Windows) and Android Studio.
2. Android Studio, Settings, Languages & Frameworks, Android SDK:
   * SDK Platforms tab: tick the newest Android version.
   * SDK Tools tab: tick **Android SDK Command-line Tools**, **Android SDK Build-Tools** and **NDK (Side by side)**, then Apply.
3. Windows Settings, For developers: turn on **Developer Mode** (Flutter needs symbolic links).
4. In PowerShell:
   ```powershell
   flutter doctor --android-licenses     # press y to each
   flutter doctor -v                     # everything for Android should be ticked
   ```

## 1. Create the project

```powershell
cd C:\Users\<you>\develop
flutter create --org com.youruser --project-name noyyal --platforms android noyyal
cd noyyal
```

That makes `com.example.noyyal`. (Already have an older project called `garden_app`? Do not rename it. Create this
new one, then uninstall the old app from your phone, because a different package name installs as a second app.)

## 2. Copy in the app code

```powershell
Remove-Item test\widget_test.dart
Copy-Item -Recurse -Force <path-to>\Noyyal\App\lib\* lib\
flutter pub add http flutter_secure_storage firebase_core firebase_messaging
```

Keep the generated `pubspec.lock` (it pins the exact library versions the build used; back it up with your keystore) and build with `flutter pub get`, not `flutter pub upgrade`, so a later build uses the same versions.
In `pubspec.yaml` check the line `version:` and set it to `version: 1.0.57+1`. The part after `+` is a build number:
increase it by one every time you build an app you will install over the old one.

## 3. Android settings

Open these files in the `android\app\src\main` and `android\app` folders.

**a. `android\app\build.gradle.kts`** (or `build.gradle`): inside `defaultConfig { ... }` set the minimum Android version.
The secure-storage package needs 23:

```kotlin
minSdk = 23
```

(In the older Groovy file it is `minSdkVersion 23`.)

**b. `android\app\src\main\AndroidManifest.xml`**

1. Just above the `<application` line add these two permissions. **The first one is essential: without it a release
   build cannot reach the internet** (Flutter only adds it for debug builds).
   ```xml
   <uses-permission android:name="android.permission.INTERNET"/>
   <uses-permission android:name="android.permission.POST_NOTIFICATIONS"/>
   ```
0. After any rebuild on a new machine, and before every release build, run `python App\check_android.py C:\path\to\your\project` (Windows; `python3 App/check_android.py /path/to/project` elsewhere): it lists any of the settings below that are missing (`allowBackup`, `usesCleartextTraffic`, the permissions, `minSdk`, `pubspec.lock`). Keep your generated `android/` folder and `pubspec.yaml`/`pubspec.lock` in your own backup: this zip only carries `lib/` and the resources.
2. In the `<application` tag set these attributes (add the ones that are missing, change the existing label). **They go on `<application>`, not on `<activity>`: Android ignores `allowBackup` and `usesCleartextTraffic` on an activity, and `check_android.py` reports them as missing there.**
   ```xml
   android:label="Noyyal"
   android:icon="@mipmap/ic_launcher"
   android:roundIcon="@mipmap/ic_launcher_round"
   android:allowBackup="false"
   android:usesCleartextTraffic="false"
   ```
   `allowBackup="false"` keeps Android from copying the app's saved sign-in to a cloud backup or to another phone. (The sign-in is kept in
   Android's encrypted storage; this is an extra layer. If the line is already there, make sure it says `false`.)
   `usesCleartextTraffic="false"` is only an extra layer: Dart's own network code does not follow that Android setting. What keeps the app on HTTPS is its own check of the server address, which refuses anything that does not start with `https://`. The "copy password" button empties the clipboard after a minute only while the app stays in the foreground (Android refuses background apps access to the clipboard); it is a best-effort convenience, and the controller password is shown only once. The app does not pin the server's certificate: Funnel's certificate renews about every 60 days, so a pin would break the app.
3. Inside `<application ...>`, next to the existing `<activity>` (not inside it), add:
   ```xml
   <meta-data android:name="com.google.firebase.messaging.default_notification_icon"
              android:resource="@drawable/ic_stat_drop"/>
   <meta-data android:name="com.google.firebase.messaging.default_notification_color"
              android:resource="@color/notification_color"/>
   ```

**c. The icon.** Copy the contents of `Noyyal\App\android-res\res` into `android\app\src\main\res` (merge, replace when asked).
`android-res\icon-preview.png` shows how it looks.

## 4. Notifications with Firebase (optional, free)

Skip this section if you do not want notifications; the app works without it, and `firebase_config.dart` can stay empty.

1. Go to console.firebase.google.com, **Add project** (turn Analytics off).
2. Project settings (gear icon), **Add app**, Android. Package name: `com.example.noyyal`. Skip the other wizard steps.
3. Download `google-services.json`. You only need to read four values from it (you do not put the file in the project):

   | In `google-services.json` | Put in `lib\firebase_config.dart` |
   |---|---|
   | `project_info` > `project_id` | `firebaseProjectId` |
   | `project_info` > `project_number` | `firebaseSenderId` |
   | `client[0]` > `client_info` > `mobilesdk_app_id` | `firebaseAppId` |
   | `client[0]` > `api_key[0]` > `current_key` | `firebaseApiKey` |

   The `api_key` is not a secret, but restrict it so that nobody can spend your quota: in Google Cloud console > APIs & Services > Credentials, open the key and set **Application restrictions** to *Android apps* with the package name `com.example.noyyal` and the SHA-1 of your signing key (`keytool -list -v -keystore <your keystore>`).

4. Project settings > **Service accounts** > **Generate new private key**. This second JSON belongs on the **server**
   (docs/07, "Firebase"). Never put it in the app or in this folder.

## 5. Try it on your phone

1. On the phone: Settings, About phone, tap *Build number* 7 times; then Developer options, **USB debugging** on.
2. Connect it by USB and accept the prompt on the phone.
3. ```powershell
   flutter devices            # your phone should be listed
   flutter run
   ```
   The first build takes several minutes. Optional: bake your server address into the app so nobody types it:
   `flutter run --dart-define=SERVER_URL=https://<server>.<tailnet>.ts.net:8443`

## 6. Sign the release (do this once, keep the key forever)

Android only lets you update an installed app with a build signed by **the same key**. Make your own key and
keep a backup of it (docs/07).

```powershell
keytool -genkey -v -keystore C:\Users\<you>\noyyal-release.jks -keyalg RSA -keysize 2048 -validity 10000 -alias noyyal
```

(`keytool` is in Android Studio's `jbr\bin` folder if the command is not found.) Choose a strong password and note it.

Create `android\key.properties` (never share or commit this file):

```
storePassword=<the password>
keyPassword=<the password>
keyAlias=noyyal
storeFile=C:/Users/<you>/noyyal-release.jks
```

In `android\app\build.gradle.kts`: add these lines at the very top of the file,

```kotlin
import java.util.Properties
import java.io.FileInputStream

val keystoreProperties = Properties()
val keystorePropertiesFile = rootProject.file("key.properties")
if (keystorePropertiesFile.exists()) keystoreProperties.load(FileInputStream(keystorePropertiesFile))
```

and inside the existing `android { ... }` block add the signing configuration, and make the release build use it:

```kotlin
    signingConfigs {
        create("release") {
            keyAlias = keystoreProperties["keyAlias"] as String
            keyPassword = keystoreProperties["keyPassword"] as String
            storeFile = file(keystoreProperties["storeFile"] as String)
            storePassword = keystoreProperties["storePassword"] as String
        }
    }
```

In the existing `buildTypes { release { ... } }` change the signing line to `signingConfig = signingConfigs.getByName("release")`.
(If your project has the older Groovy `build.gradle`, follow "Sign the app" in Flutter's *Build and release an Android app* page.)

## 7. Build the APK

```powershell
flutter clean
flutter pub get
flutter analyze                  # "info" lines (deprecations, style hints) are fine; fix any "error" or "warning" before you build
flutter build apk --release
```

The file is `build\app\outputs\flutter-apk\app-release.apk`. Optional, smaller files for modern phones only:
`flutter build apk --release --split-per-abi` then use `app-arm64-v8a-release.apk`.

## 8. Install it

* Copy the APK to the phone (USB, Drive, WhatsApp to yourself) and open it. Allow "install unknown apps" for that app when asked.
* Or by cable: `adb install -r build\app\outputs\flutter-apk\app-release.apk`.
* Give the same APK to your other users the same way.

To release an update later when the project already exists, follow section 8a.

## 8a. Updating the app when the project already exists

Use this when you built the app before and have a new package (new version of `Noyyal`). **Do not create a new project:**
your signing key, `android\key.properties` and `google-services.json` live in the old one, and an APK signed with a different key
cannot be installed over the old app.

1. Unzip the new package somewhere else, for example `C:\temp\Noyyal`.
2. Replace only the `lib` folder of your project (the folder that contains `pubspec.yaml`). In PowerShell, with your own paths:
   ```powershell
   Remove-Item C:\path\to\your\project\lib -Recurse -Force
   Copy-Item C:\temp\Noyyal\Noyyal\App\lib C:\path\to\your\project\lib -Recurse
   ```
   Leave alone: the whole `android\` folder (signing setup, `key.properties`, `google-services.json`), the keystore file, and `pubspec.yaml`
   except for step 3. The package's `App\android-res` folder only matters for a brand new project (section 3); an existing project
   already has those files.
3. Open `pubspec.yaml` and raise the `version:` line so the phone sees an update, for example `version: 1.0.57+5`. The number after `+`
   must be higher than the one you built last time (the part before it is just the name shown in the app).
4. Build:
   ```powershell
   cd C:\path\to\your\project
   flutter clean
   flutter pub get
   flutter analyze
   flutter build apk --release
   ```
   Lines marked "info" in `flutter analyze` are fine. An **error** or a **warning** is not: fix it (or report it to whoever maintains the
   package) before you build.
5. Install `build\app\outputs\flutter-apk\app-release.apk` as in section 8: copy it to the phone and open it, or
   `adb install -r build\app\outputs\flutter-apk\app-release.apk`. It installs over the old app; the sign-in and settings survive.

If Android says the app cannot be installed over the old one, the APK was signed with a different key. Check that
`android\key.properties` still points to your original keystore, and that `flutter build` did not create a new debug-signed APK.

Packages that change only the backend or the firmware (see the update section of docs/03 for that version) need no new APK.

## 8b. Optional: block screenshots

To keep the app out of screenshots, screen recordings and the recent-apps preview (the sign-in and password screens show credentials), add one line to the Android activity.
Open `android/app/src/main/kotlin/com/youruser/noyyal/MainActivity.kt` and make it:

```kotlin
package com.example.noyyal

import android.os.Bundle
import android.view.WindowManager
import io.flutter.embedding.android.FlutterActivity

class MainActivity : FlutterActivity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        window.setFlags(WindowManager.LayoutParams.FLAG_SECURE, WindowManager.LayoutParams.FLAG_SECURE)
    }
}
```

This applies to the whole app, so you cannot screenshot any screen of it either. Rebuild as in step 7. Skip it if you want screenshots.

## 9. If something goes wrong

| Symptom | Fix |
|---|---|
| Works with `flutter run` but the release APK says it cannot connect | The `INTERNET` permission is missing (step 3b) |
| `sdkmanager not found` / licences | Install Command-line Tools (step 0) and run `flutter doctor --android-licenses` |
| Build fails on the NDK | Install the NDK (Side by side) in the Android Studio SDK Manager, then `flutter clean` |
| "Building with plugins requires symlink support" | Turn on Windows Developer Mode |
| A counter demo appears | `lib\main.dart` is the template; copy the files from `App\lib` again |
| "Secure connection failed" at sign-in | The server address must start with `https://` and include `:8443`; check `/api/health` in the phone browser |
| No notifications | Firebase values empty or wrong; `GARDEN_FCM_CREDENTIALS` not set on the server; notifications blocked in the phone's app settings; check the log line "Push notifications are on" |
| Build error mentioning `google-services` | You do not need that file or its Gradle plugin; remove them if you added them |
| After the version update the old app is not replaced | The new APK was signed with a different key. Uninstall once, reinstall, and keep the same key from now on |
