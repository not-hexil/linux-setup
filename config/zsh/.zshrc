#
# zsh
#

[[ -o interactive ]] || return

# Caelestia colours
command cat ~/.local/state/caelestia/sequences.txt 2>/dev/null

# History
HISTFILE=~/.zsh_history
HISTSIZE=100000
SAVEHIST=100000
setopt SHARE_HISTORY HIST_IGNORE_ALL_DUPS HIST_IGNORE_SPACE
setopt INTERACTIVE_COMMENTS

# Completion
autoload -Uz compinit && compinit
zstyle ':completion:*' menu select
zstyle ':completion:*' matcher-list 'm:{a-zA-Z}={A-Za-z}'

# Mark prompts for foot
autoload -Uz add-zsh-hook
_mark_prompt() { printf '\e]133;A\e\\' }
add-zsh-hook precmd _mark_prompt

# Prompt and tools
ZLE_RPROMPT_INDENT=0
eval "$(starship init zsh)"
eval "$(direnv hook zsh)"
eval "$(zoxide init zsh --cmd cd)"

alias ls='eza --icons --group-directories-first'

# Plugins
source /usr/share/zsh/plugins/zsh-autosuggestions/zsh-autosuggestions.zsh
source /usr/share/zsh/plugins/zsh-syntax-highlighting/zsh-syntax-highlighting.zsh
source /usr/share/zsh/plugins/zsh-history-substring-search/zsh-history-substring-search.zsh

# Keys
bindkey -e
bindkey '^[[A' history-substring-search-up
bindkey '^[OA' history-substring-search-up
bindkey '^[[B' history-substring-search-down
bindkey '^[OB' history-substring-search-down
bindkey '^[[1;3C' forward-word
bindkey '^[[1;3D' backward-word
bindkey '^[[1;5C' forward-word
bindkey '^[[1;5D' backward-word
bindkey '^[[H' beginning-of-line
bindkey '^[[F' end-of-line
bindkey '^[[3~' delete-char

typeset -A abbrs=(
  lg 'lazygit'  gd 'git diff'  ga 'git add .'  gc 'git commit -am'
  gl 'git log'  gs 'git status'  gst 'git stash'  gsp 'git stash pop'
  gp 'git push'  gpl 'git pull'  gsw 'git switch'  gsm 'git switch main'
  gb 'git branch'  gbd 'git branch -d'  gco 'git checkout'  gsh 'git show'
  l 'ls'  ll 'ls -l'  la 'ls -a'  lla 'ls -la'
)
_abbr_expand() {
  local sep='*[[:space:];|&]'
  local word=${LBUFFER##${~sep}}
  local before=${LBUFFER%"$word"}
  [[ -n $word && -n ${abbrs[$word]} ]] || return 0
  [[ $before =~ '(^|[;|&])[[:space:]]*$' ]] && LBUFFER=$before${abbrs[$word]}
  return 0
}
_abbr_space() { _abbr_expand; zle self-insert }
_abbr_enter() { _abbr_expand; zle accept-line }
zle -N _abbr_space
zle -N _abbr_enter
bindkey ' ' _abbr_space
bindkey '^M' _abbr_enter
