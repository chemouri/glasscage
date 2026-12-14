#compdef glasscage gcage
# zsh completion for Glasscage CLI + configured aliases.
# Loaded from ~/.local/share/zsh/site-functions/_<cli> (symlinked by self-install).
#
# Deliberately thin: every candidate comes from `<cli> __complete`.
_glasscage() {
  local -a candidates
  local prev="${words[CURRENT-1]}"

  case "$prev" in
    mount|link|cp)
      _files -/
      return
      ;;
  esac

  candidates=(${(f)"$("${words[1]}" __complete ${words[2,CURRENT-1]} 2>/dev/null)"})
  compadd -a candidates
}
_glasscage "$@"
