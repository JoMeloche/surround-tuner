#!/usr/bin/env bash
# Build and install Surround Tuner as a Flatpak for the current user.
# Works on Bazzite and any Linux with Flatpak. Run it again to update.
#
#   ./install.sh            build and install (updates the checkout first)
#   ./install.sh --no-pull  build what's in this folder as is
set -euo pipefail

APP_ID=io.github.jomeloche.SurroundTuner
GNOME=51
cd "$(dirname "$(readlink -f "$0")")"

say() { printf '\033[1;35m==>\033[0m %s\n' "$*"; }
die() { printf '\033[1;31mError:\033[0m %s\n' "$*" >&2; exit 1; }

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

say "Done! Open \"Surround Tuner\" from your app menu, or run:"
echo "    flatpak run $APP_ID"
