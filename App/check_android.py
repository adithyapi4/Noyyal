#!/usr/bin/env python3
"""Checks that the hand-made Android settings (docs/02 steps 6 to 8) are still in your generated Flutter project.

A rebuild on a new machine (a fresh "flutter create") silently loses them. Run before every release build:
    python check_android.py C:\\path\\to\\your\\project      (Windows; python3 on Linux/macOS)
Exit code 0 = nothing missing, 1 = something to fix, 2 = wrong folder. Lines marked WARN are worth a look but do not fail.
"""
import glob
import os
import re
import sys

MIN_SDK = 23


def strip_xml_comments(text):
    return re.sub(r"<!--.*?-->", "", text, flags=re.S)


def strip_gradle_comments(text):
    text = re.sub(r"/\*.*?\*/", "", text, flags=re.S)
    return re.sub(r"//[^\n]*", "", text)


def check(project):
    """Returns a list of (status, message): status is 'ok', 'MISSING' or 'WARN'."""
    out = []
    man_path = os.path.join(project, "android", "app", "src", "main", "AndroidManifest.xml")
    if not os.path.isfile(man_path):
        return None
    with open(man_path, encoding="utf-8") as f:
        man = strip_xml_comments(f.read())

    app_tag = re.search(r"<application\b[^>]*>", man, flags=re.S)
    app_tag = app_tag.group(0) if app_tag else ""
    for attr, label in (('android:allowBackup="false"', 'allowBackup="false" (the saved sign-in is not copied to a backup)'),
                        ('android:usesCleartextTraffic="false"', 'usesCleartextTraffic="false" (no plain http)')):
        out.append(("ok" if attr in app_tag else "MISSING", label + " in the <application> tag"))

    for perm, label in (("android.permission.INTERNET", "INTERNET permission (a release build cannot reach the server without it)"),
                        ("android.permission.POST_NOTIFICATIONS", "POST_NOTIFICATIONS permission")):
        found = re.search(r'<uses-permission\b[^>]*android:name="%s"' % re.escape(perm), man, flags=re.S)
        out.append(("ok" if found else "MISSING", label + " as a <uses-permission>"))

    referenced = "@drawable/ic_stat_drop" in man
    res = os.path.join(project, "android", "app", "src", "main", "res")
    files = glob.glob(os.path.join(res, "drawable*", "ic_stat_drop.*"))
    if referenced and files:
        out.append(("ok", "notification icon: referenced in the manifest and the drawable file exists"))
    elif referenced:
        out.append(("MISSING", "notification icon: the manifest names @drawable/ic_stat_drop but no file android/app/src/main/res/drawable*/ic_stat_drop.* exists"))
    else:
        out.append(("MISSING", "notification icon: @drawable/ic_stat_drop is not referenced in the manifest"))

    gradle = next((p for p in (os.path.join(project, "android", "app", "build.gradle.kts"),
                               os.path.join(project, "android", "app", "build.gradle")) if os.path.isfile(p)), None)
    if not gradle:
        out.append(("MISSING", "android/app/build.gradle(.kts) not found"))
    else:
        with open(gradle, encoding="utf-8") as f:
            g = strip_gradle_comments(f.read())
        # minSdk = 23 | minSdkVersion 23 | minSdkVersion(23) | minSdk.set(23)
        m = re.search(r"\bminSdk(?:Version)?\b\s*(?:=|\(|\.set\()?\s*(\d+)", g)
        if m:
            n = int(m.group(1))
            out.append(("ok" if n >= MIN_SDK else "MISSING", "minSdk is %d (needs %d or higher)" % (n, MIN_SDK)))
        elif re.search(r"\bminSdk(?:Version)?\b\s*(?:=|\()?\s*flutter\.minSdkVersion", g):
            out.append(("WARN", "minSdk comes from flutter.minSdkVersion: it follows your Flutter version. Set it to a number "
                                "(minSdk = %d) in %s so it cannot change under you" % (MIN_SDK, os.path.basename(gradle))))
        else:
            out.append(("MISSING", "no minSdk line found in " + os.path.basename(gradle)))

    out.append(("ok" if os.path.isfile(os.path.join(project, "pubspec.lock"))
                else "MISSING", "pubspec.lock present (keep it with your backup)"))
    return out


def main(argv):
    project = argv[1] if len(argv) > 1 else "."
    results = check(project)
    if results is None:
        print("No android/app/src/main/AndroidManifest.xml in %r: give the path of your Flutter project" % project)
        return 2
    for status, msg in results:
        print("%-8s %s" % (status, msg))
    bad = any(s == "MISSING" for s, _ in results)
    print("Fix the lines marked MISSING (docs/02) before building." if bad else "All good.")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
