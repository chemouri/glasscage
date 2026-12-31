# Reproducible CLI tape for egress enforcement & secret backup/restore checks.
# Regenerate locally from the repo root with:
#   vhs docs/demo/egress-and-secrets.tape

Output docs/demo/egress-and-secrets.gif

Require gcage

Set Shell "bash"
Set FontSize 15
Set Width 1100
Set Height 640
Set Padding 20
Set TypingSpeed 40ms
Set Theme "Catppuccin Mocha"

Hide
Type "export PS1='$ '" Enter
Type "clear" Enter
Show

Sleep 500ms
Type "gcage status" Enter
Sleep 2s

Type "gcage egress status" Enter
Sleep 2s

Type "gcage egress enforce" Enter
Sleep 2s

Type "gcage egress test example.com claude" Enter
Sleep 2s

Type "gcage backup-secrets --help | head -n 20" Enter
Sleep 2s

Type "gcage restore-secrets --help | head -n 20" Enter
Sleep 2.5s
