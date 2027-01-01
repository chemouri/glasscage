# Reproducible read-only overview demo of the Glasscage CLI.
# Regenerate locally from the repo root with:
#   vhs docs/demo/overview.tape

Output docs/demo/overview.gif

Require gcage

Set Shell "bash"
Set FontSize 15
Set Width 1180
Set Height 640
Set Padding 20
Set TypingSpeed 40ms
Set Theme "Catppuccin Mocha"

Hide
Type "export PS1='$ '" Enter
Type "clear" Enter
Show

Sleep 500ms
Type "gcage banner" Enter
Sleep 2s

Type "gcage --help | head -n 24" Enter
Sleep 2.5s

Type "gcage profile show" Enter
Sleep 2s

Type "gcage status" Enter
Sleep 1.8s

Type "gcage egress status" Enter
Sleep 2s

Type "gcage egress test example.com devin" Enter
Sleep 2.5s

Type "gcage restore-secrets --help" Enter
Sleep 2.5s
