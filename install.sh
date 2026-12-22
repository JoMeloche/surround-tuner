#!/usr/bin/env bash
# Install Surround Tuner as a Flatpak for the current user.
# Works on Bazzite and any Linux with Flatpak. Later versions install from
# inside the app; running this again also updates.
#
# Without a checkout it installs the ready-made build of the newest release,
# and builds from source only when there is none for this PC.
#
#   curl -fsSL https://raw.githubusercontent.com/jomeloche/surround-tuner/main/install.sh | bash
#   ... | bash -s -- --source   build the latest code instead of the release
#   ./install.sh            from a checkout: update it, build and install
#   ./install.sh --no-pull  build what's in this folder as is
set -euo pipefail

APP_ID=io.github.jomeloche.SurroundTuner
GNOME=51
REPO_URL=https://github.com/jomeloche/surround-tuner.git
LATEST_URL="${SURROUND_TUNER_LATEST_URL:-https://api.github.com/repos/jomeloche/surround-tuner/releases/latest}"
SRC_DIR="${SURROUND_TUNER_SRC:-$HOME/.local/share/surround-tuner/src}"

say() { printf '\033[1;35m==>\033[0m %s\n' "$*"; }
die() { printf '\033[1;31mError:\033[0m %s\n' "$*" >&2; exit 1; }

add_flathub() {
    if ! flatpak remotes --user --columns=name | grep -qx flathub; then
        say "Adding the Flathub remote for your user"
        flatpak remote-add --user --if-not-exists flathub https://dl.flathub.org/repo/flathub.flatpakrepo
    fi
}

finish() {
    # If the engine was already running, restart it so it uses the new version's config.
    if systemctl --user is-active --quiet surround-tuner-engine.service 2>/dev/null; then
        systemctl --user restart surround-tuner-engine.service || true
    fi
    if systemctl --user is-active --quiet surround-tuner-mic.service 2>/dev/null; then
        systemctl --user restart surround-tuner-mic.service || true
    fi
    # The background process (auto-switch and phone remote) keeps running the old
    # version until it restarts. It isn't there unless one of them is on.
    systemctl --user try-restart surround-tuner-agent.service 2>/dev/null || true
    say "Done! Open \"Surround Tuner\" from your app menu, or run:"
    echo "    flatpak run $APP_ID"
}

# Install the newest release's ready-made build. Fails when there is none.
install_release() {
    local url out
    url="$(curl -fsSL "$LATEST_URL" | grep -o "\"browser_download_url\": *\"[^\"]*-$(uname -m)\.flatpak\"" \
        | head -n 1 | sed 's/.*"\(https[^"]*\)"$/\1/')" || return 1
    [[ -n "$url" ]] || return 1
    add_flathub
    tmp="$(mktemp -d)"
    trap 'rm -rf "$tmp"' EXIT
    say "Downloading ${url##*/}"
    curl -fL --progress-bar -o "$tmp/surround-tuner.flatpak" "$url" || return 1
    say "Installing (the first time also downloads the GNOME runtime, which can take a while)"
    if ! out="$(LC_ALL=C flatpak install --user --noninteractive --bundle "$tmp/surround-tuner.flatpak" 2>&1 </dev/null)"; then
        if [[ "$out" != *"already installed"* ]]; then
            printf '%s\n' "$out" >&2
            return 1
        fi
        say "You already have the newest version"
    fi
}

command -v flatpak >/dev/null || die "Flatpak is not installed. Install it with your package manager first (Bazzite already has it)."

# Run from a checkout when there is one; otherwise (curl | bash) fetch the
# code into $SRC_DIR first.
here="$(dirname "$(readlink -f "${BASH_SOURCE[0]:-$0}")" 2>/dev/null || true)"
if [[ -n "$here" && -f "$here/flatpak/$APP_ID.yml" ]]; then
    cd "$here"
else
    if [[ "${1:-}" != "--source" ]]; then
        if install_release; then
            finish
            exit 0
        fi
        say "No ready-made build could be installed. Building from source instead."
    fi
    command -v git >/dev/null || die "git is not installed."
    if [[ -d "$SRC_DIR/.git" ]]; then
        cd "$SRC_DIR"
    else
        say "Downloading Surround Tuner to $SRC_DIR"
        mkdir -p "$(dirname "$SRC_DIR")"
        git clone --depth 1 "$REPO_URL" "$SRC_DIR"
        cd "$SRC_DIR"
    fi
fi

if [[ "${1:-}" != "--no-pull" ]] && [[ -d .git ]]; then
    say "Updating the source code"
    git pull --ff-only || say "Could not update (local changes?). Building the current code."
fi

add_flathub

say "Installing the build tools and GNOME $GNOME runtime (first time only, can take a while)"
flatpak install --user --noninteractive flathub \
    org.flatpak.Builder "org.gnome.Platform//$GNOME" "org.gnome.Sdk//$GNOME"

say "Building and installing Surround Tuner"
flatpak run org.flatpak.Builder --user --install --force-clean \
    --state-dir="${XDG_CACHE_HOME:-$HOME/.cache}/surround-tuner/flatpak-builder" \
    "${XDG_CACHE_HOME:-$HOME/.cache}/surround-tuner/build-dir" \
    "flatpak/$APP_ID.yml"

finish
