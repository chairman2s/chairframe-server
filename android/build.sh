#!/usr/bin/env bash
# Builds android/build/eo1frame.apk without Gradle (README.md). Needs a JDK (17 or newer), and the Android SDK's
# build tools and a platform in $ANDROID_HOME.
set -euo pipefail
cd "$(dirname "$0")"

SDK="${ANDROID_HOME:-$HOME/Android/Sdk}"
BT="${BUILD_TOOLS:-$(ls -d "$SDK"/build-tools/* | sort -V | tail -1)}"
JAR="${ANDROID_JAR:-$SDK/platforms/android-34/android.jar}"
KEY="${KEYSTORE:-$HOME/.android/eo1frame.keystore}"

rm -rf build && mkdir -p build/gen build/classes build/test

"$BT/aapt2" compile --dir res -o build/res.zip
# Target 28: newer targets restrict starting things from the background, for no gain on a frame
"$BT/aapt2" link -o build/base.apk -I "$JAR" --manifest AndroidManifest.xml build/res.zip --java build/gen \
  --min-sdk-version 26 --target-sdk-version 28 --version-code 5 --version-name 2.0

find src build/gen -name '*.java' -print0 | xargs -0 javac -Xlint:-options --release 11 -classpath "$JAR" -d build/classes

javac --release 11 -classpath build/classes:"$JAR" -d build/test test/*.java
for t in NightTest FinderTest; do
  java -classpath build/test:build/classes:"$JAR" "com.github.chairman2s.eo1frame.$t"
done

find build/classes -name '*.class' -print0 | xargs -0 "$BT/d8" --release --min-api 26 --lib "$JAR" --output build
(cd build && python3 -c 'import zipfile; zipfile.ZipFile("base.apk", "a", zipfile.ZIP_DEFLATED).write("classes.dex")')
"$BT/zipalign" -f 4 build/base.apk build/aligned.apk

# Android installs an update only if it is signed with the same key: keep this file
if [ ! -f "$KEY" ]; then
  mkdir -p "$(dirname "$KEY")"
  keytool -genkeypair -keystore "$KEY" -storepass android -keypass android -alias eo1frame -keyalg RSA -keysize 2048 \
    -validity 20000 -dname "CN=eo1frame" 2>/dev/null
  echo "Made a new signing key: $KEY"
fi
"$BT/apksigner" sign --ks "$KEY" --ks-pass pass:android --out build/eo1frame.apk build/aligned.apk
echo "Built android/build/eo1frame.apk ($(stat -c %s build/eo1frame.apk) bytes)"
