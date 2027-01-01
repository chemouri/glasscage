# fish completion for Glasscage CLI + configured aliases.
# Installed into ~/.config/fish/completions/<cli>.fish (symlink to this file)
# by `gcage self-install`.
#
# Deliberately thin: every candidate comes from `<cli> __complete`, so this
# file stays automatically in sync whenever subcommands or flags change.

function __fish_gcage_complete
    set -l tokens (commandline -opc)
    if test (count $tokens) -lt 1
        return
    end
    set -l cli $tokens[1]
    set -l prev $tokens[-1]

    switch $prev
        case mount link cp
            __fish_complete_directories (commandline -ct)
            return
    end

    set -l args
    if test (count $tokens) -gt 1
        set args $tokens[2..-1]
    end

    command $cli __complete $args 2>/dev/null
end

for __gcage_cmd in gcage glasscage devc
    complete -c $__gcage_cmd -f -a '(__fish_gcage_complete)'
end
set -e __gcage_cmd
