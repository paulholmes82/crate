#!/bin/sh
# One-off: create Crate's release signing key and give it to GitHub Actions.
# Run on the Mac Mini from the repo folder (~/docker/crate). Needs keytool (JDK) and a logged-in gh.
#
# The key and its password go in ~/docker/crate-signing/ (outside the repo). BACK THAT FOLDER UP:
# an update signed with a different key won't install over the app.
set -eu
DIR="$HOME/docker/crate-signing"
KS="$DIR/crate-release.jks"
REPO="paulholmes82/crate"

if [ -e "$KS" ]; then echo "$KS already exists; not overwriting it." >&2; exit 1; fi
KEYTOOL=$(command -v keytool || echo /opt/homebrew/opt/openjdk@17/bin/keytool)

mkdir -p "$DIR" && chmod 700 "$DIR"
openssl rand -base64 24 | tr -d '/+=' > "$DIR/password.txt"
chmod 600 "$DIR/password.txt"
PW=$(cat "$DIR/password.txt")

"$KEYTOOL" -genkeypair -keystore "$KS" -alias crate -keyalg RSA -keysize 2048 -validity 10000 \
  -storepass "$PW" -keypass "$PW" -dname "CN=Crate"
chmod 600 "$KS"

base64 -i "$KS" | gh secret set CRATE_KEYSTORE_BASE64 --repo "$REPO"
gh secret set CRATE_KEYSTORE_PASSWORD --repo "$REPO" < "$DIR/password.txt"
gh secret set CRATE_KEY_PASSWORD --repo "$REPO" < "$DIR/password.txt"

echo
echo "Done. Key: $KS (password in $DIR/password.txt). Back up that folder."
echo "Start the first build:  gh workflow run android.yml --repo $REPO"
