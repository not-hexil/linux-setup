# linux-setup

A ready-made Hyprland desktop for Arch-based Linux, built on [Caelestia](https://github.com/caelestia-dots/caelestia).
One installer takes you from a bare console to the desktop below: packages, configs, login screen and services.
You choose everything on screen, down to single packages. Then it runs in the terminal, with the progress on top.

![Desktop with the dashboard, launcher and quick settings open](screenshots/desktop.webp)

| fastfetch | btop and micro |
| --- | --- |
| ![fastfetch in foot](screenshots/fastfetch.webp) | ![btop and micro side by side](screenshots/tiling.webp) |

## What you get

| | |
| --- | --- |
| Compositor | Hyprland, scrolling layout |
| Shell and theming | Caelestia, colours follow the wallpaper |
| Login screen | greetd with Astra Airlock |
| Terminal | foot |
| Command line | fish, bash and zsh with the same abbreviations, starship prompt |
| Editors | Zed, micro, Vim |
| Files | Thunar |

To change any of it, see [LINKS.md](LINKS.md): every project, its documentation, and where its config is in this repo.

## Before you start

You need:

- CachyOS, Arch or another Arch-based system. Other distributions will not work.
- an internet connection and a normal user that can use `sudo`
- for NVIDIA cards, the NVIDIA driver. The installer does not install it, it only warns when it is missing.
- on plain Arch, for the gaming packages: `multilib` enabled in `/etc/pacman.conf`

Good to know:

- **162 core packages are ticked at the start**, besides Caelestia and what it installs. Untick what you do not want.
  Gaming, development and extra packages start unticked. On plain Arch, packages that only CachyOS has are skipped.
- **It takes a while.** The core packages and Caelestia took about 35 minutes on a fast PC, because some AUR packages
  are compiled. Caelestia's installer asks a few questions near the end, so stay close.
- **AUR packages run build scripts written by other users.** Tick "Ask before each package" to read them first.
- **It changes system settings.** The login screen is replaced, the locale is set to `en_US.UTF-8` and the keyboard to `us`.
  Edit the files in `etc/portable/` to change that.
- **It turns on the firewall**, which blocks incoming connections, SSH too.
- **It replaces your configs.** Yours are first copied to `~/.linux-setup-backup/<timestamp>/`.

## Install

On a fresh system without a desktop, log in on the console and run:

```bash
sudo pacman -S --needed git
git clone <repo-url> linux-setup
cd linux-setup
./restore.sh
```

The installer has no options to remember. It shows every package by category:

| Key | Does |
| --- | --- |
| arrows | move; right opens a category, left closes it |
| `Space` | tick or untick a package or a whole category |
| `a` | tick all or none of a category |
| `+` | add any other package by name, from the repos or the AUR |
| `Enter` | continue |
| `q` | quit |

The first category, "What to do", chooses the parts: Caelestia, user configs, system files and services. Tick
"Preview only" to see every step without changing anything.
Already have a desktop? Untick what you want to keep as it is.

Then these steps run in the normal terminal. The top line shows the progress. The bottom line lights up when a
password is needed. `q` stops after the current step, or `Ctrl`+`Q` while a step asks you questions.

1. Updates the system and installs `paru`.
2. Installs your packages, one category at a time.
3. Installs Caelestia, after all other packages. `quickshell-git` and `ftxui` come from the AUR, because the versions
   CachyOS offers (`noctalia-qs` and `ftxui-git`) break it. Then Caelestia's own installer asks which parts you want.
4. Copies the configs over Caelestia's defaults and enables the services.

If a step fails, you can retry it, retry it and answer every question yourself, or skip it. You can run the
installer again at any time: it skips what is already installed. The log is `~/.local/state/linux-setup/install.log`.

Reboot at the end.

## After the install

- **Podman** replaces Docker if you chose it: `docker` and `podman compose` commands work, without root.
- **Git:** set your identity. An existing one in `~/.gitconfig` is kept.

  ```bash
  git config --global user.name "<name>"
  git config --global user.email "<email>"
  git config --global sendemail.smtpUser "<smtp login>"   # only for git send-email
  ```

- **Wallpaper:** pick one, and the colours follow it: `caelestia wallpaper --help`.
- **Monitors:** Hyprland uses each monitor's preferred mode. Set resolution and refresh rate in HyprMod.
- **Cursor:** the config expects a theme named `sweet-cursors`, which is not included. Install it, or change
  `cursorTheme` in `~/.config/hypr/variables.lua`.

## Keys

| Key | Action | Key | Action |
| --- | --- | --- | --- |
| `Super` | launcher | `Super` + `Q` | close window |
| `Super` + `T` | terminal | `Super` + `F` | fullscreen |
| `Super` + `W` | browser | `Super` + `Alt` + `Space` | float window |
| `Super` + `C` | editor | `Super` + `V` | clipboard history |
| `Super` + `E` | files | `Super` + `Shift` + `S` | screenshot a region |
| `Super` + `1`–`0` | go to workspace | `Super` + `L` | lock |

The rest are in [`config/hypr/variables.lua`](config/hypr/variables.lua).

## Make it yours

| Path | Contents |
| --- | --- |
| `config/<app>/` | goes to `~/.config/<app>/` |
| `config/bash`, `config/zsh`, `config/git`, `config/agents` | dotfiles in your home folder |
| `config/starship`, `config/xdg` | single files in `~/.config/` |
| `packages/` | package lists by category, and service lists. A `[Name]` line starts a category |
| `etc/portable/` | system files for `/etc` |
| `local-llm/` | not installed: a [guide](local-llm/README.md) and configs for running AI models locally |
| `restore.sh`, `installer/` | the installer |

Fork the repo, change the files and run `./restore.sh` to apply them. `@HOME@` in a config becomes your home folder.
Put your own Hyprland changes in `~/.config/caelestia/hypr-user.lua` and `hypr-vars.lua`.

To undo a run, copy your files back from `~/.linux-setup-backup/<timestamp>/`.

No passwords, keys or browser data are stored here.

## License

[GNU General Public License, version 3 only](LICENSE) (`GPL-3.0-only`).

Many configs are based on the [Caelestia dotfiles](https://github.com/caelestia-dots/caelestia), also under GPL version 3.
These third-party parts keep their own MIT license:

- `config/micro/syntax/`: [micro](https://github.com/micro-editor/micro)
- `config/micro/colorschemes/`: [Catppuccin](https://github.com/catppuccin/micro)
- `config/hypr/utils/json.lua`: [rxi](https://github.com/rxi/json.lua)
- the Discord theme in `config/vesktop/themes/`: based on [Midnight](https://github.com/refact0r/midnight-discord)
- `config/agents/skills/find-skills/`: [skills](https://github.com/vercel-labs/skills)
- `local-llm/pi/extensions/subagent/` and `git-checkpoint.ts`: based on the [Pi](https://pi.dev) examples
