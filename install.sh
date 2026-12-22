#!/usr/bin/env bash
# Build and install Surround Tuner as a Flatpak for the current user.
# Works on Bazzite and any Linux with Flatpak. Run it again to update.
#
#   curl -fsSL https://raw.githubusercontent.com/jomeloche/surround-tuner/main/install.sh | bash
#   ./install.sh            from a checkout: update it, build and install
#   ./install.sh --no-pull  build what's in this folder as is
set -euo pipefail

APP_ID=io.github.jomeloche.SurroundTuner
GNOME=51
REPO_URL=https://github.com/jomeloche/surround-tuner.git
SRC_DIR="${SURROUND_TUNER_SRC:-$HOME/.local/share/surround-tuner/src}"

say() { printf '\033[1;35m==>\033[0m %s\n' "$*"; }
die() { printf '\033[1;31mError:\033[0m %s\n' "$*" >&2; exit 1; }

# Run from a checkout when there is one; otherwise (curl | bash) fetch the
# code into $SRC_DIR first.
here="$(dirname "$(readlink -f "${BASH_SOURCE[0]:-$0}")" 2>/dev/null || true)"
if [[ -n "$here" && -f "$here/flatpak/$APP_ID.yml" ]]; then
    cd "$here"
else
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

command -v flatpak >/dev/null || die "Flatpak is not installed. Install it with your package manager first (Bazzite already has it)."

if [[ "${1:-}" != "--no-pull" ]] && [[ -d .git ]]; then
    say "Updating the source code"
    git pull --ff-only || say "Could not update (local changes?). Building the current code."
fi

if ! flatpak remotes --user --columns=name | grep -qx flathub; then
    say "Adding the Flathub remote for your user"
    flatpak remote-add --user --if-not-exists flathub https://dl.flathub.org/repo/flathub.flatpakrepo
fi

say "Installing the build tools and GNOME $GNOME runtime (first time only, can take a while)"
flatpak install --user --noninteractive flathub \
    org.flatpak.Builder "org.gnome.Platform//$GNOME" "org.gnome.Sdk//$GNOME"

say "Building and installing Surround Tuner"
flatpak run org.flatpak.Builder --user --install --force-clean \
    --state-dir="${XDG_CACHE_HOME:-$HOME/.cache}/surround-tuner/flatpak-builder" \
    "${XDG_CACHE_HOME:-$HOME/.cache}/surround-tuner/build-dir" \
    "flatpak/$APP_ID.yml"

# If the engine was already running, restart it so it uses the new version's config.
if systemctl --user is-active --quiet surround-tuner-engine.service 2>/dev/null; then
    systemctl --user restart surround-tuner-engine.service || true
fi

# The background process (auto-switch and phone remote) keeps running the old
# version until it restarts. It isn't there unless one of them is on.
systemctl --user try-restart surround-tuner-agent.service 2>/dev/null || true

say "Done! Open \"Surround Tuner\" from your app menu, or run:"
echo "    flatpak run $APP_ID"
