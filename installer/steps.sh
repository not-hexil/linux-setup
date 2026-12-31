#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-only
# The steps behind the installer. tui.py runs them one at a time: steps.sh STEP [ARGUMENTS].
# DRY=1          only print what would happen
# INTERACTIVE=1  let pacman and paru ask their questions
set -euo pipefail

REPO=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
BACKUP=${BACKUP:-$HOME/.linux-setup-backup/$(date +%Y%m%d-%H%M%S)}
DRY=${DRY:-0}

if ((${INTERACTIVE:-0})); then YES=(); else YES=(--noconfirm); fi
PARU=(paru "${YES[@]}")
((${#YES[@]} == 0)) || PARU+=(--skipreview)

# The interface repeats these lines in its summary.
warn() { printf 'NOTE: %s\n' "$*"; }
run()  { if ((DRY)); then printf 'would run: %s\n' "$*"; else "$@"; fi; }

# put SOURCE DEST: copy one file, backing up a different existing one.
put() {
  local src=$1 dest=$2 tmp
  tmp=$(mktemp)
  # @HOME@ stands for the home folder in files that cannot expand $HOME.
  if grep -qIF '@HOME@' "$src"; then
    sed "s|@HOME@|$HOME|g" "$src" >"$tmp"
  else
    cat -- "$src" >"$tmp"
  fi
  if [[ $src == */config/git/.gitconfig ]]; then
    # Keep this machine's identity if it has one.
    local name='' email='' smtp=''
    if [[ -f $dest ]]; then
      name=$(git config --file "$dest" user.name || true)
      email=$(git config --file "$dest" user.email || true)
      smtp=$(git config --file "$dest" sendemail.smtpuser || true)
    fi
    [[ -z $name ]] || sed -i "s|@GIT_NAME@|$name|" "$tmp"
    [[ -z $email ]] || sed -i "s|@GIT_EMAIL@|$email|" "$tmp"
    [[ -z $smtp ]] || sed -i "s|@SMTP_USER@|$smtp|" "$tmp"
    if grep -q '@GIT_NAME@\|@GIT_EMAIL@\|@SMTP_USER@' "$tmp"; then
      warn "set user.name, user.email and sendemail.smtpuser in ~/.gitconfig"
    fi
  fi
  if [[ -f $dest ]] && cmp -s -- "$tmp" "$dest"; then
    rm -f -- "$tmp"; return
  fi
  if ((DRY)); then
    echo "would write: $dest"
    rm -f -- "$tmp"; return
  fi
  if [[ -e $dest || -L $dest ]]; then
    mkdir -p -- "$BACKUP/$(dirname -- "${dest#"$HOME"/}")"
    cp -a -- "$dest" "$BACKUP/${dest#"$HOME"/}"
  fi
  mkdir -p -- "$(dirname -- "$dest")"
  cat -- "$tmp" >"$dest"
  chmod --reference="$src" -- "$dest"
  rm -f -- "$tmp"
  echo "wrote: $dest"
}

# put_tree SOURCE_DIR DEST_DIR: put every file below a folder.
put_tree() {
  local file
  while IFS= read -r -d '' file; do
    put "$file" "$2/${file#"$1"/}"
  done < <(find "$1" -type f -print0)
}

# installed NAME: true only for that exact package, not for one that provides it.
installed() { [[ $(pacman -Qq "$1" 2>/dev/null) == "$1" ]]; }

pac() { run sudo pacman -S --needed "${YES[@]}" "$@"; }

update_system() { run sudo pacman -Syu "${YES[@]}"; }

# Packages that other packages can only choose between, so that pacman does not pick
# an unwanted one (jack2, pulseaudio, a driver for another graphics card), and paru.
foundation() {
  pac base-devel git pipewire-jack pipewire-pulse wireplumber noto-fonts xdg-desktop-portal-hyprland
  graphics_driver "$@"
  # Before any AUR build: those that need Rust would otherwise install rust, which conflicts with rustup.
  if [[ " $* " == *" rustup "* ]]; then
    pac rustup
    rust_setup
  fi
  ensure_paru
}

graphics_driver() {
  local dev vendor=none name
  for dev in /sys/bus/pci/devices/*; do
    [[ $(<"$dev/class") == 0x03* ]] || continue
    case $(<"$dev/vendor") in
      0x10de) vendor=nvidia; break ;;
      0x1002) vendor=amd ;;
      0x8086) [[ $vendor == amd ]] || vendor=intel ;;
    esac
  done
  case $vendor in
    nvidia) name=vulkan-nouveau; ! installed nvidia-utils || name=nvidia-utils ;;
    amd)    name=vulkan-radeon ;;
    intel)  name=vulkan-intel ;;
    none)   name=vulkan-swrast ;;
  esac
  pacman -T vulkan-driver >/dev/null || pac "$name"
  if [[ " $* " == *" gaming "* ]] && pacman -Si "lib32-$name" >/dev/null 2>&1; then
    pacman -T lib32-vulkan-driver >/dev/null || pac "lib32-$name"
  fi
  # Look in every installed kernel: after an update the running one may be gone.
  if [[ $vendor == nvidia && -z $(find /usr/lib/modules -name 'nvidia.ko*' -print -quit) ]]; then
    warn "NVIDIA card without the NVIDIA driver: install it before you start Hyprland"
  fi
}

ensure_paru() {
  ! command -v paru >/dev/null || return 0
  if pacman -Si paru >/dev/null 2>&1; then
    pac paru
  elif ((DRY)); then
    echo "would build: paru from the AUR"
  else
    # makepkg -s and -i run "sudo -k", which always asks for the password again.
    # So makepkg only builds, and pacman is called from here.
    local dir rust=0 file files=()
    if ! command -v cargo >/dev/null; then pac --asdeps rust; rust=1; fi
    mkdir -p -- "${XDG_CACHE_HOME:-$HOME/.cache}"
    dir=$(mktemp -d -p "${XDG_CACHE_HOME:-$HOME/.cache}")
    git clone https://aur.archlinux.org/paru.git "$dir/paru"
    (cd "$dir/paru" && makepkg)
    for file in "$dir"/paru/paru-*.pkg.tar*; do
      [[ $file == */paru-debug-* ]] || files+=("$file")
    done
    sudo pacman -U "${YES[@]}" "${files[@]}"
    if ((rust)); then sudo pacman -Rns "${YES[@]}" rust; fi
    rm -rf -- "$dir"
  fi
}

# install NAME...: from the repos if they have it, otherwise from the AUR.
install() {
  local available pkg repo=() other=() failed=0
  available=$(pacman -Slq)
  for pkg; do
    if installed "$pkg"; then
      echo "already installed: $pkg"
    # GRUB packages only make sense where GRUB is the bootloader.
    elif [[ $pkg == *grub* && ! -d /boot/grub ]]; then
      echo "GRUB is not used here, skipped: $pkg"
    elif grep -qxF -- "$pkg" <<<"$available"; then
      repo+=("$pkg")
    else
      other+=("$pkg")
    fi
  done
  if ((${#repo[@]})); then
    pac "${repo[@]}" || { echo "FAILED: ${repo[*]}"; failed=1; }
  fi
  for pkg in "${other[@]}"; do
    case $pkg in
      # CachyOS parts; its kernels would take hours to build.
      linux-cachyos*|cachyos-*|chwd|grub-*) warn "only for CachyOS, skipped: $pkg" ;;
      steam|lib32-*) warn "needs the multilib repo in /etc/pacman.conf, skipped: $pkg" ;;
      *)
        if ((DRY)) || paru -Si "aur/$pkg" >/dev/null 2>&1; then
          echo "from the AUR: $pkg"
          run "${PARU[@]}" -S --needed "aur/$pkg" || { echo "FAILED: $pkg"; failed=1; }
        else
          warn "not found in the repos or the AUR, skipped: $pkg"
        fi ;;
    esac
  done
  return "$failed"
}

# The CachyOS repos offer noctalia-qs as quickshell-git and ftxui-git as ftxui.
# Both break Caelestia, so the real ones replace them before Caelestia needs them.
caelestia_deps() {
  local pkg todo=()
  for pkg in quickshell-git ftxui caelestia-cli; do
    installed "$pkg" || todo+=("aur/$pkg")
  done
  ((${#todo[@]})) || { echo "already installed"; return 0; }
  # --useask: let the real ones replace noctalia-qs, quickshell and ftxui-git.
  run "${PARU[@]}" --useask -S --needed "${todo[@]}"
  ((DRY)) && return 0
  for pkg in quickshell-git ftxui caelestia-cli; do
    installed "$pkg" || { echo "FAILED: $pkg from the AUR is not installed"; return 1; }
  done
}

caelestia_install() {
  if [[ -e ${XDG_STATE_HOME:-$HOME/.local/state}/caelestia/dots-state.json ]]; then
    echo "Caelestia is already set up, skipped. To redo it: caelestia install"
  else
    run caelestia install --no-upgrade
  fi
}

# Podman for everyday use: without root, with short image names and for tools that expect Docker.
podman_setup() {
  if ! grep -q "^$USER:" /etc/subuid || ! grep -q "^$USER:" /etc/subgid; then
    run sudo usermod --add-subuids 100000-165535 --add-subgids 100000-165535 "$USER"
    run podman system migrate
  fi
  put "$REPO/installer/podman/registries.conf" "$HOME/.config/containers/registries.conf"
  put "$REPO/installer/podman/docker-host.conf" "$HOME/.config/environment.d/docker-host.conf"
  # Silences the "Emulate Docker CLI using podman" message.
  [[ -e /etc/containers/nodocker ]] || run sudo touch /etc/containers/nodocker
  run systemctl --user enable podman.socket
}

rust_setup() {
  if ((DRY)); then echo "would run: rustup default stable"; return 0; fi
  if rustup default >/dev/null 2>&1; then echo "a toolchain is already set"; else rustup default stable; fi
}

restore_configs() {
  local dir name
  for dir in "$REPO"/config/*/; do
    dir=${dir%/} name=${dir##*/}
    case $name in
      bash|zsh)  put_tree "$dir" "$HOME" ;;
      starship)  put "$dir/starship.toml" "$HOME/.config/starship.toml" ;;
      git)       put "$dir/.gitconfig" "$HOME/.gitconfig"
                 put "$dir/ignore" "$HOME/.config/git/ignore" ;;
      xdg)       put_tree "$dir" "$HOME/.config" ;;
      agents)    put_tree "$dir" "$HOME/.agents" ;;
      *)         put_tree "$dir" "$HOME/.config/$name" ;;
    esac
  done

  if [[ ! -e $HOME/.claude/skills/find-skills ]]; then
    run mkdir -p "$HOME/.claude/skills"
    run ln -s ../../.agents/skills/find-skills "$HOME/.claude/skills/find-skills"
  fi
}

install_system() {
  local file dest
  while IFS= read -r -d '' file; do
    dest=/etc/${file#"$REPO"/etc/portable/}
    case $dest in
      /etc/greetd/*|/etc/pam.d/greetd)
        # Without these programs the login screen would not start.
        if ! command -v cage >/dev/null || ! command -v astra-airlock >/dev/null; then
          warn "cage or astra-airlock missing, skipped $dest"; continue
        fi ;;
    esac
    cmp -s -- "$file" "$dest" && continue
    if [[ -e $dest ]]; then
      run mkdir -p "$BACKUP$(dirname -- "$dest")"
      run sudo cp -a -- "$dest" "$BACKUP$dest"
    fi
    case $dest in
      /etc/ufw/user*.rules) run sudo install -Dm640 -- "$file" "$dest" ;;
      *) run sudo install -Dm644 -- "$file" "$dest" ;;
    esac
  done < <(find "$REPO/etc/portable" -type f -print0)
  run sudo locale-gen
}

enable_services() {
  local unit
  while IFS= read -r unit; do
    [[ $unit != *@.* ]] || continue
    if systemctl cat "$unit" >/dev/null 2>&1; then
      run sudo systemctl enable "$unit" || warn "could not enable $unit"
    else
      warn "system unit not found: $unit"
    fi
  done <"$REPO/packages/services-system.txt"

  run systemctl --user daemon-reload
  while IFS= read -r unit; do
    if ((DRY)) || systemctl --user cat "$unit" >/dev/null 2>&1; then
      run systemctl --user enable "$unit" || warn "could not enable $unit"
    else
      warn "user unit not found: $unit"
    fi
  done <"$REPO/packages/services-user.txt"
}

step=$1; shift
case $step in
  update)         update_system ;;
  foundation)     foundation "$@" ;;
  install)        install "$@" ;;
  caelestia-deps) caelestia_deps ;;
  caelestia)      caelestia_install ;;
  podman)         podman_setup ;;
  configs)        restore_configs ;;
  system)         install_system ;;
  services)       enable_services ;;
  *) echo "unknown step: $step" >&2; exit 2 ;;
esac
