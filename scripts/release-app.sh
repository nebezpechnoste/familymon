#!/usr/bin/env bash
# Build and publish the Android app as a GitHub release. Installed copies find
# it there and offer the update (android/README.md, "Update the app").
#
#   ./scripts/release-app.sh build     # signed APK and its description in dist/app
#   ./scripts/release-app.sh publish   # the release on GitHub, from dist/app
#
# Two steps, so that the build can be looked at first. The signing key comes
# from the environment (FAMILYMON_KEYSTORE and the rest: android/README.md,
# "Build settings"). The version is the number of commits, which only goes up.
set -euo pipefail

REPO="$(cd "$(dirname "$0")/.." && pwd)"
OUT="$REPO/dist/app"
cd "$REPO"

# What is published must be what everybody can read in the repository.
[ -z "$(git status --porcelain)" ] || { echo "commit or stash first" >&2; exit 1; }
git fetch --quiet origin main
git merge-base --is-ancestor HEAD origin/main || { echo "push first" >&2; exit 1; }

CODE="$(git rev-list --count HEAD)"
NAME="$(TZ=UTC0 git show -s --format=%cd --date=format-local:%Y.%m.%d).$CODE"
APK="familymon-$CODE.apk"

case "${1:-}" in
build)
    : "${FAMILYMON_KEYSTORE:?no signing key: see android/README.md, Build settings}"
    SLUG="$(gh repo view --json nameWithOwner --jq .nameWithOwner)"
    # As -P: a setting in ~/.gradle/gradle.properties would go before the environment.
    (cd android && ./gradlew --no-daemon --quiet \
        "-Pfamilymon.versionCode=$CODE" "-Pfamilymon.versionName=$NAME" \
        "-Pfamilymon.updateUrl=https://github.com/$SLUG/releases/latest/download/familymon.json" \
        lintDebug testDebugUnitTest assembleRelease)
    BUILT="$(python3 -c 'import json, sys; e = json.load(open(sys.argv[1]))["elements"][0]
print(e["versionCode"], e["versionName"])' android/app/build/outputs/apk/release/output-metadata.json)"
    [ "$BUILT" = "$CODE $NAME" ] || { echo "the APK says $BUILT, not $CODE $NAME" >&2; exit 1; }
    rm -rf "$OUT"
    mkdir -p "$OUT"
    cp android/app/build/outputs/apk/release/app-release.apk "$OUT/$APK"
    SUM="$(sha256sum < "$OUT/$APK")"
    printf '{"version_code": %s, "version_name": "%s", "apk": "%s", "sha256": "%s"}\n' \
        "$CODE" "$NAME" "$APK" "${SUM%% *}" > "$OUT/familymon.json"
    echo "built $OUT/$APK ($NAME)"
    ;;
publish)
    [ -f "$OUT/$APK" ] || { echo "no build of this commit: run '$0 build' first" >&2; exit 1; }
    gh release create "app-$CODE" "$OUT/$APK" "$OUT/familymon.json" \
        --target "$(git rev-parse HEAD)" --latest --title "Android app $NAME" \
        --notes "The parent's Android app. Installed copies offer this update by themselves."
    ;;
*)
    echo "usage: $0 build|publish" >&2
    exit 2
    ;;
esac
