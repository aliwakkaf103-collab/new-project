#!/usr/bin/env bash
# Builds the installable Android app (APK) that wraps the web site. Needs: JDK 17, Android SDK (platforms;android-34, build-tools;34.0.0).
#   SDK=/path/to/sdk SITE_URL=https://your-host/chat KEYSTORE=korona.jks ./build.sh   ->  out/korona.apk
# The APK is signed with KEYSTORE (created on first run). Keep that file: updates must be signed with the same key.
set -euo pipefail
cd "$(dirname "$0")"
SDK=${SDK:?set SDK}; BT=$SDK/build-tools/34.0.0; JAR=$SDK/platforms/android-34/android.jar
SITE_URL=${SITE_URL:-https://new-project-assistant-production.up.railway.app/chat}; KEYSTORE=${KEYSTORE:-korona.jks}
rm -rf build out; mkdir -p build/gen build/cls out
sed "s#<string name=\"site_url\">[^<]*</string>#<string name=\"site_url\">$SITE_URL</string>#" res/values/strings.xml > build/strings.xml && cp build/strings.xml res/values/strings.xml
"$BT/aapt2" compile --dir res -o build/res.zip
"$BT/aapt2" link -o build/base.apk -I "$JAR" --manifest AndroidManifest.xml --java build/gen --min-sdk-version 24 --target-sdk-version 34 --version-code 1 --version-name 1.0 build/res.zip
javac -source 8 -target 8 -bootclasspath "$JAR" -classpath "$JAR" -d build/cls build/gen/app/korona/R.java src/app/korona/MainActivity.java -Xlint:none 2>&1 | grep -v '^Note:' || test ${PIPESTATUS[0]} -eq 0
"$BT/d8" --lib "$JAR" --min-api 24 --output build $(find build/cls -name '*.class')
cp build/base.apk build/unsigned.apk && (cd build && zip -q unsigned.apk classes.dex)
"$BT/zipalign" -f 4 build/unsigned.apk build/aligned.apk
# The keystore password is never stored in the repo: pass KS_PASS in the environment. On first run without
# one, a random password is generated and printed once; keep it with the .jks file (updates need both).
if [ -z "${KS_PASS:-}" ]; then
  if [ -f "$KEYSTORE" ]; then echo "KS_PASS is required for the existing keystore" >&2; exit 1; fi
  KS_PASS=$(openssl rand -hex 16); echo "Generated KS_PASS (save it, shown once): $KS_PASS"
fi
export KS_PASS
if [ ! -f "$KEYSTORE" ]; then
  keytool -genkeypair -keystore "$KEYSTORE" -alias korona -keyalg RSA -keysize 2048 -validity 36500 -storepass "$KS_PASS" -keypass "$KS_PASS" -dname "CN=Korona" >/dev/null 2>&1
fi
"$BT/apksigner" sign --ks "$KEYSTORE" --ks-key-alias korona --ks-pass env:KS_PASS --key-pass env:KS_PASS --out out/korona.apk build/aligned.apk
"$BT/apksigner" verify --verbose out/korona.apk | head -3
ls -la out/korona.apk
