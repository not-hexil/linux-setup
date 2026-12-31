#
# bash
#

# If not running interactively, don't do anything
[[ $- != *i* ]] && return

# ble.sh: load first, attach on the last line
[[ -r /usr/share/blesh/ble.sh ]] && source /usr/share/blesh/ble.sh --attach=none

# Caelestia colours
command cat ~/.local/state/caelestia/sequences.txt 2>/dev/null

# PATH
export PATH="$HOME/.local/share/../bin:$PATH"
export PATH="$HOME/.cargo/bin:$PATH"          # Diptych (Rust toolchain)
export PATH="$PATH:$HOME/.local/bin" # Android CLI

# History
HISTSIZE=100000
HISTFILESIZE=100000
HISTCONTROL=ignoreboth:erasedups
shopt -s histappend

# Completion
bind 'set completion-ignore-case on'
if command -v uv >/dev/null; then
  eval "$(uv generate-shell-completion bash)"
  eval "$(uvx --generate-shell-completion bash)"
fi

alias ls='eza --icons --group-directories-first'
alias grep='grep --color=auto'

# Prompt and tools
eval "$(starship init bash)"
eval "$(direnv hook bash)"
eval "$(zoxide init bash --cmd cd)"

# Mark prompts for foot
PROMPT_COMMAND+=('printf "\e]133;A\e\\"')

# Up/Down: substring history search
if [[ ${BLE_VERSION-} ]]; then
  _my_ble_keys() {
    ble-bind -m emacs -f up   history-substring-search-backward
    ble-bind -m emacs -f down history-substring-search-forward
  }
  blehook/eval-after-load keymap_emacs _my_ble_keys
fi

if [[ ${BLE_VERSION-} ]]; then
  ble-sabbrev -l lg='lazygit' gd='git diff' ga='git add .' gc='git commit -am' \
    gl='git log' gs='git status' gst='git stash' gsp='git stash pop' \
    gp='git push' gpl='git pull' gsw='git switch' gsm='git switch main' \
    gb='git branch' gbd='git branch -d' gco='git checkout' gsh='git show' \
    l='ls' ll='ls -l' la='ls -a' lla='ls -la'
fi

if [[ ${BLE_VERSION-} ]]; then
  bleopt edit_magic_accept=sabbrev:verify-syntax
  bleopt exec_errexit_mark=
fi

# Keep last
[[ ! ${BLE_VERSION-} ]] || ble-attach
