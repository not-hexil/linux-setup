# CUSTOM ALIASES
alias ls='eza --icons --group-directories-first'
alias at-cat='arttime --nolearn -a colorowl2 -b colorowl3 -t "We don\'t sleep at night - Owls"'
alias cat='bat --paging=never'
alias grep='rg'
alias top='btop'
alias claude='$HOME/.local/bin/claude'
# using bat as the manpager
set -gx MANPAGER "sh -c 'col -bx | bat -l man -p'"
set -gx MANROFFOPT "-c"

# CUSTOM FUNCTIONS
function fish_greeting
    set -l pad (string repeat -n 55 ' ') # Change 8 to whatever padding you want

    echo -ne '\x1b[38;5;16m'  # Set colour to primary
    printf "$pad%s\n" \
        '              __         ____                          __' \
        '             / /_  ___  / / /_  ____  __  ______  ____/ /' \
        '            / __ \/ _ \/ / __ \/ __ \/ / / / __ \/ __  / ' \
        '           / / / /  __/ / /_/ / /_/ / /_/ / / / / /_/ /  ' \
        '          /_/ /_/\___/_/_.___/\____/\__,_/_/ /_/\__,_/   '
    set_color normal
    command -v fastfetch &> /dev/null && fastfetch --key-padding-left 5
end

function mkcd
    mkdir -p $argv[1] && cd $argv[1]
end

function extract
    if test -f $argv[1]
        switch $argv[1]
            case '*.tar.bz2'
                tar xjf $argv[1]
            case '*.tar.gz'
                tar xzf $argv[1]
            case '*.tar.xz'
                tar xJf $argv[1]
            case '*.tar.zst'
                unzstd $argv[1]
            case '*.bz2'
                bunzip2 $argv[1]
            case '*.gz'
                gunzip $argv[1]
            case '*.tar'
                tar xf $argv[1]
            case '*.zip'
                unzip $argv[1]
            case '*.7z'
                7z x $argv[1]
            case '*'
                echo "Unknown archive format: $argv[1]"
        end
    else
        echo "File not found: $argv[1]"
    end
end

function fe
    set -l file (fzf --preview 'bat --style=numbers --color=always --line-range :100 {}')
    if test -n "$file"
        $EDITOR "$file"
    end
end


