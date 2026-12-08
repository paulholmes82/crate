#!/bin/sh
# One-off: create Crate's release signing key and give it to GitHub Actions.
# Run on the Mac Mini from the repo folder (~/docker/crate). Needs a logged-in gh, and either a JDK
# or Docker (without a JDK, keytool runs in a throwaway Java container).
#
# The key and its password go in ~/docker/crate-signing/ (outside the repo). BACK THAT FOLDER UP:
# an update signed with a different key won't install over the app.
set -eu
DIR="$HOME/docker/crate-signing"
KS="$DIR/crate-release.jks"
REPO="paulholmes82/crate"

if [ -s "$KS" ]; then echo "$KS already exists; not overwriting it." >&2; exit 1; fi

mkdir -p "$DIR" && chmod 700 "$DIR"
[ -s "$DIR/password.txt" ] || openssl rand -base64 24 | tr -d '/+=' > "$DIR/password.txt"
chmod 600 "$DIR/password.txt"
PW=$(cat "$DIR/password.txt")

# macOS ships a /usr/bin/keytool stub that only works with a JDK installed, so test that it runs.
if keytool -help >/dev/null 2>&1; then
  keytool -genkeypair -keystore "$KS" -alias crate -keyalg RSA -keysize 2048 -validity 10000 \
    -storepass "$PW" -keypass "$PW" -dname "CN=Crate"
else
  echo "No Java here; running keytool in Docker (eclipse-temurin:17-jre)…"
  docker run --rm -v "$DIR:/k" eclipse-temurin:17-jre sh -c \
    'keytool -genkeypair -keystore /k/crate-release.jks -alias crate -keyalg RSA -keysize 2048 \
       -validity 10000 -storepass "$(cat /k/password.txt)" -keypass "$(cat /k/password.txt)" -dname "CN=Crate"'
fi
[ -s "$KS" ] || { echo "The keystore wasn't created." >&2; exit 1; }
chmod 600 "$KS"

base64 -i "$KS" | gh secret set CRATE_KEYSTORE_BASE64 --repo "$REPO"
gh secret set CRATE_KEYSTORE_PASSWORD --repo "$REPO" < "$DIR/password.txt"
gh secret set CRATE_KEY_PASSWORD --repo "$REPO" < "$DIR/password.txt"

echo
echo "Done. Key: $KS (password in $DIR/password.txt). Back up that folder."
echo "Start the first build:  gh workflow run android.yml --repo $REPO"
