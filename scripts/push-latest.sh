#!/bin/bash
# Push latest: copy the current GitHub release onto the release named LATEST.
#
# Finds the version GitHub marks Latest (2.1.1, not the LATEST release
# itself). When LATEST already has that commit and the same files, it
# stops. Otherwise it asks once, then downloads those files, checks their
# SHA-256, and republishes LATEST with the same commit, notes, and files.
# The version release stays the one GitHub marks Latest, so the next run
# still finds it. Pushing the LATEST tag builds nothing: only version tags
# start .github/workflows/release.yml.
#
#   scripts/push-latest.sh [--yes]
#
# --yes skips the question before replacing LATEST.
set -euo pipefail

# ---------------------------------------------------------------- settings
PROJECT_DIR=".."       # the project's folder, from this script's folder
PROJECT_NAME="Runner"  # for notifications and the log folder
REMOTE="origin"
LATEST_TAG="LATEST"
# ---------------------------------------------------------------- the rest
# Started from a Runner launcher there's no terminal, so each run's output
# also goes to a log (the last run only), and a notification says how it
# ended. SCRIPTS_QUIET=1 skips notifications and dialogs; a dialog then
# answers Cancel unless the script was given its answer as an option.

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/$PROJECT_DIR" && pwd)"
cd "$ROOT"
PROJECT_NAME="${PROJECT_NAME:-$(basename "$ROOT")}"
SCRIPT="$(basename "${BASH_SOURCE[0]}" .sh)"
TITLE="$PROJECT_NAME $SCRIPT"
STEP="Starting"
if [ "$(uname)" = "Darwin" ]; then
  LOG_DIR="${SCRIPTS_LOG_DIR:-$HOME/Library/Logs/$PROJECT_NAME}"
else
  LOG_DIR="${SCRIPTS_LOG_DIR:-${XDG_STATE_HOME:-$HOME/.local/state}/$PROJECT_NAME/logs}"
fi
LOG="$LOG_DIR/$SCRIPT.log"
mkdir -p "$LOG_DIR"
: >"$LOG"
exec > >(tee -a "$LOG") 2>&1
echo "==> $TITLE, $(date '+%Y-%m-%d %H:%M:%S'), in $ROOT"

_quiet() { [ "${SCRIPTS_QUIET:-0}" = "1" ]; }
# AppleScript strings end at a double quote, so they become single quotes.
_as() { local text="$1"; printf '%s' "${text//\"/\'}"; }

notify() {
  _quiet && return 0
  if command -v osascript >/dev/null 2>&1; then
    osascript -e "display notification \"$(_as "$2")\" with title \"$(_as "$1")\"" >/dev/null 2>&1 || true
  elif command -v notify-send >/dev/null 2>&1; then
    notify-send "$1" "$2" >/dev/null 2>&1 || true
  fi
}

_on_failure() {
  local code=$?
  [ "$BASH_SUBSHELL" -eq 0 ] || return 0  # $(...) failures are reported where they're seen
  echo "ERROR: $STEP failed (exit $code)" >&2
  notify "$TITLE failed" "$STEP failed (exit $code). Log: ${LOG/#$HOME/~}"
}
set -o errtrace
trap _on_failure ERR

# fail MESSAGE: stop on purpose, saying why.
fail() { trap - ERR; echo "STOPPED: $1" >&2; notify "$TITLE stopped" "$1"; exit 1; }
# succeed MESSAGE: it worked.
succeed() { echo "==> $1"; notify "$TITLE" "$1"; }

# confirm MESSAGE BUTTON: true if the user presses BUTTON, not Cancel.
confirm() {
  _quiet && return 1
  command -v osascript >/dev/null 2>&1 || return 1
  osascript -e "display dialog \"$(_as "$1")\" buttons {\"Cancel\", \"$(_as "$2")\"} \
default button \"Cancel\" cancel button \"Cancel\" with title \"$(_as "$TITLE")\"" >/dev/null 2>&1
}

sha256_file() {
  if command -v shasum >/dev/null 2>&1; then
    shasum -a 256 "$1" | awk '{print $1}'
  else
    sha256sum "$1" | awk '{print $1}'
  fi
}

# asset_fp TAG: one line per file, name, digest, and size, sorted by name.
asset_fp() {
  gh release view "$1" --json assets \
    --jq '.assets | sort_by(.name) | .[] | [.name, (.digest // ""), (.size | tostring)] | @tsv'
}

# release_body TAG: the notes, with the trailing newline command substitution drops.
release_body() {
  gh release view "$1" --json body --jq .body
}

windows_url() {
  local name repo
  name="$(gh release view "$LATEST_TAG" --json assets \
    --jq '.assets[] | select(.name | test("windows-x64\\.exe$")) | .name' || true)"
  repo="$(gh repo view --json nameWithOwner --jq .nameWithOwner || true)"
  [ -n "$name" ] && [ -n "$repo" ] || return 0
  printf 'https://github.com/%s/releases/download/%s/%s\n' "$repo" "$LATEST_TAG" "$name"
}

# ---------------------------------------------------------------- the copy
yes=0
for arg in "$@"; do
  case "$arg" in
    --yes) yes=1 ;;
    -h|--help) sed -n '2,14p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
    -*) fail "Unknown option: $arg (try --help)" ;;
    *) fail "Unexpected argument: $arg (try --help)" ;;
  esac
done

command -v gh >/dev/null 2>&1 || fail "gh is not installed, so the releases cannot be read."

STEP="Fetching tags from $REMOTE"
git fetch --quiet --force --tags "$REMOTE"

STEP="Finding the latest release"
# Version tags only. The LATEST release is a copy, so it is not a candidate.
# Prefer the one GitHub marks Latest; otherwise the newest published version.
wanted="$(gh release list --exclude-drafts --exclude-pre-releases --limit 50 \
  --json tagName,isLatest \
  --jq '[.[] | select(.tagName | test("^[0-9]+\\.[0-9]+\\.[0-9]+$"))] | (map(select(.isLatest)) | .[0].tagName) // .[0].tagName')"
[ -n "$wanted" ] && [ "$wanted" != "null" ] || fail "There is no version release like 2.1.1 yet."
echo "==> Latest release is $wanted"

STEP="Reading $wanted"
commit="$(git rev-parse -q --verify "refs/tags/$wanted^{commit}")" \
  || fail "The tag $wanted is not in this clone."
src_fp="$(asset_fp "$wanted")"
[ -n "$src_fp" ] || fail "$wanted has no files to copy."
src_body="$(release_body "$wanted")"

have_release=0
latest_commit=""
latest_fp=""
latest_body=""
if gh release view "$LATEST_TAG" >/dev/null 2>&1; then
  have_release=1
  latest_commit="$(git rev-parse -q --verify "refs/tags/$LATEST_TAG^{commit}" || true)"
  latest_fp="$(asset_fp "$LATEST_TAG")"
  latest_body="$(release_body "$LATEST_TAG")"
fi

if [ "$have_release" -eq 1 ] && [ "$latest_commit" = "$commit" ] \
  && [ "$latest_fp" = "$src_fp" ] && [ "$latest_body" = "$src_body" ]; then
  windows_url || true
  succeed "$LATEST_TAG is already $wanted."
  exit 0
fi

need_files=1
if [ "$have_release" -eq 1 ] && [ "$latest_commit" = "$commit" ] && [ "$latest_fp" = "$src_fp" ]; then
  need_files=0
fi

STEP="Asking before replacing $LATEST_TAG"
if [ "$yes" -eq 0 ]; then
  if [ "$need_files" -eq 1 ]; then
    confirm "Copy $wanted onto the LATEST release? The files and notes there will match $wanted. $wanted stays the release GitHub marks Latest." "Copy" \
      || fail "Cancelled. $LATEST_TAG was not changed."
  else
    confirm "Update the LATEST release notes to match $wanted?" "Update" \
      || fail "Cancelled. $LATEST_TAG was not changed."
  fi
fi

work="$(mktemp -d "${TMPDIR:-/tmp}/push-latest.XXXXXX")"
trap 'rm -rf "$work"' EXIT
notes="$work/notes.md"
assets="$work/assets"
mkdir -p "$assets"
printf '%s\n' "$src_body" >"$notes"

if [ "$need_files" -eq 0 ]; then
  STEP="Updating the LATEST release notes"
  gh release edit "$LATEST_TAG" --notes-file "$notes" --title "$LATEST_TAG"
  windows_url || true
  succeed "$LATEST_TAG notes now match $wanted."
  exit 0
fi

STEP="Downloading $wanted"
gh release download "$wanted" --dir "$assets" --clobber

STEP="Checking the downloaded files"
while IFS="$(printf '\t')" read -r name digest size; do
  [ -n "$name" ] || continue
  path="$assets/$name"
  [ -f "$path" ] || fail "The download of $wanted is missing $name."
  [ -n "$digest" ] && [ "$digest" != "null" ] || fail "$name from $wanted has no SHA-256, so it was not copied."
  sum="$(sha256_file "$path")"
  [ "sha256:$sum" = "$digest" ] || fail "$name does not match the SHA-256 published for $wanted."
  actual="$(wc -c <"$path" | tr -d '[:space:]')"
  [ "$actual" = "$size" ] || fail "$name is the wrong size for $wanted."
done <<EOF
$src_fp
EOF

if [ "$have_release" -eq 1 ]; then
  immutable="$(gh release view "$LATEST_TAG" --json isImmutable --jq .isImmutable)"
  [ "$immutable" = "true" ] && fail "The LATEST release is immutable, so its files cannot be replaced."
  STEP="Removing the current LATEST release"
  gh release delete "$LATEST_TAG" --yes --cleanup-tag
fi

STEP="Moving the $LATEST_TAG tag"
git tag -d "$LATEST_TAG" >/dev/null 2>&1 || true
git tag -a "$LATEST_TAG" -m "Latest release: $wanted" "$commit"
git push --force "$REMOTE" "refs/tags/$LATEST_TAG"

STEP="Publishing the LATEST release"
files=()
while IFS= read -r path; do
  files+=("$path")
done <<EOF
$(find "$assets" -type f | sort)
EOF
[ "${#files[@]}" -gt 0 ] || fail "There are no files to publish."
gh release create "$LATEST_TAG" "${files[@]}" \
  --target "$commit" \
  --title "$LATEST_TAG" \
  --notes-file "$notes" \
  --latest=false \
  --verify-tag

STEP="Checking the published LATEST release"
published="$(asset_fp "$LATEST_TAG")"
[ "$published" = "$src_fp" ] || fail "$LATEST_TAG was published but its files do not match $wanted."
published_commit="$(git rev-parse "refs/tags/$LATEST_TAG^{commit}")"
[ "$published_commit" = "$commit" ] || fail "$LATEST_TAG does not point at $wanted."
windows_url || true
succeed "$LATEST_TAG now matches $wanted."
