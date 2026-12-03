#!/usr/bin/env bash
# Builds Zono for TV (LG + Android TV) into tv/ in the repository and pushes it.
# The files always have the same names, so zono.be/apps, zono.be/apk and zono.be/lg show the new version by themselves.
# (Not a GitHub release: "latest" belongs to Zono for Windows, whose updater reads it.)
# Needs: ares-package (webOS CLI), the Android SDK, and ZONO_TV_KEYSTORE + ZONO_TV_KEYSTORE_PASSWORD (never in git).
# Usage: tools/release-tv.sh "what changed"
set -euo pipefail
cd "$(dirname "$0")/.."
VERSION=$(grep -o 'VERSION = "[^"]*"' webos/js/app.js | cut -d'"' -f2)
NOTES=${1:-"Zono for TV $VERSION"}
OUT=$(mktemp -d)

rm -rf webos/dist && sh webos/build.sh >/dev/null  # only the app's own files (no tests or notes on the TV)
cp webos/dist/*_"$VERSION"_all.ipk "$OUT/Zono-TV.ipk"
# two editions: the APK on zono.be updates itself ("site"); the Play Store bundle leaves updates to Play ("play")
(cd android && ./gradlew --no-daemon -q assembleSiteRelease bundlePlayRelease)
cp android/app/build/outputs/apk/site/release/app-site-release.apk "$OUT/Zono-TV.apk"
PLAY_BUNDLE="$OUT/Zono-TV-$VERSION-play.aab"
cp android/app/build/outputs/bundle/playRelease/app-play-release.aab "$PLAY_BUNDLE"

mkdir -p tv
cp "$OUT/Zono-TV.ipk" "$OUT/Zono-TV.apk" tv/
# version/date: the Android APK (its self-update reads these); lgVersion/lgDate: the LG package (zono.be/apps shows it)
TODAY=$(date +%F)
printf '{"version": "%s", "date": "%s", "apk": %s, "ipk": %s, "lgVersion": "%s", "lgDate": "%s"}\n' "$VERSION" "$TODAY" \
  "$(stat -c%s tv/Zono-TV.apk)" "$(stat -c%s tv/Zono-TV.ipk)" "$VERSION" "$TODAY" > tv/version.json
git add tv
git commit -qm "Zono TV $VERSION: $NOTES" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
git push -q
echo "Zono TV $VERSION is online (zono.be/apps, zono.be/apk, zono.be/lg)."
echo "For the Play Store (upload in Play Console > Release): $PLAY_BUNDLE"
