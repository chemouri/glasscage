# bash completion for Glasscage CLI + configured aliases.
# Sourced by bash-completion from ~/.local/share/bash-completion/completions/<cli>
# (a symlink to this file), installed by `glasscage self-install`.
#
# Deliberately thin: every candidate comes from `<cli> __complete`, so this file
# never needs touching when a subcommand is added.
_glasscage_completions() {
  local cur prev candidates line
  cur="${COMP_WORDS[COMP_CWORD]}"
  prev="${COMP_WORDS[COMP_CWORD-1]}"

  case "$prev" in
    mount|link|cp)
      COMPREPLY=()
      while IFS= read -r line; do
        COMPREPLY+=("$line")
      done < <(compgen -d -- "$cur")
      return 0
      ;;
  esac

  candidates="$("${COMP_WORDS[0]}" __complete "${COMP_WORDS[@]:1:COMP_CWORD-1}" 2>/dev/null)"

  COMPREPLY=()
  while IFS= read -r line; do
    COMPREPLY+=("${line// /\\ }")
  done < <(IFS=$'\n' compgen -W "$candidates" -- "$cur")
  return 0
}

# Register completion for the primary CLI and every alias declared in brand.env.
_glasscage_register_completions() {
  local src_dir root name
  src_dir="$(cd "$(dirname "$(readlink -f "${BASH_SOURCE[0]}" 2>/dev/null || printf '%s' "${BASH_SOURCE[0]}")")" 2>/dev/null && pwd)"
  root="${src_dir%/scripts}"
  if [[ -f "$src_dir/_brand.sh" ]]; then
    # shellcheck source=scripts/_brand.sh
    source "$src_dir/_brand.sh"
    load_brand "$root"
    while IFS= read -r name; do
      [[ -n "$name" ]] && complete -F _glasscage_completions "$name"
    done < <(brand_cli_names)
  else
    complete -F _glasscage_completions glasscage
    complete -F _glasscage_completions gcage
  fi
}
_glasscage_register_completions
