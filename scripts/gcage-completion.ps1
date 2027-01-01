# PowerShell tab completion for Glasscage CLI (`gcage`, `glasscage`, `devc`).
# Source from your PowerShell $PROFILE:
#   . "$env:LOCALAPPDATA\glasscage\repo\scripts\gcage-completion.ps1"
#
# Deliberately thin and strictly 7-bit ASCII (PowerShell 5.1+ / 7+ compatible):
# every candidate comes dynamically from `<cli> __complete`.

$script:__GcageCompletionBlock = {
    param(
        [string]$wordToComplete,
        [System.Management.Automation.Language.CommandAst]$commandAst,
        [int]$cursorPosition
    )

    $prevEap = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    try {
        $elements = $commandAst.CommandElements
        if (-not $elements -or $elements.Count -lt 1) {
            return
        }

        $cli = $elements[0].Extent.Text
        if (-not $cli) {
            return
        }

        $priorArgs = New-Object System.Collections.Generic.List[string]
        for ($i = 1; $i -lt $elements.Count; $i++) {
            $el = $elements[$i]
            if ($el.Extent.StartOffset -ge $cursorPosition) {
                break
            }
            if ($el.Extent.EndOffset -ge $cursorPosition) {
                break
            }
            $text = $el.Extent.Text
            if ($text) {
                $priorArgs.Add($text)
            }
        }

        $prev = if ($priorArgs.Count -gt 0) { $priorArgs[$priorArgs.Count - 1] } else { "" }
        if ($prev -in @("mount", "link", "cp")) {
            $dirs = Get-ChildItem -Directory -ErrorAction SilentlyContinue | Where-Object {
                $_.Name.StartsWith($wordToComplete, [System.StringComparison]::OrdinalIgnoreCase)
            }
            foreach ($d in $dirs) {
                [System.Management.Automation.CompletionResult]::new(
                    $d.Name,
                    $d.Name,
                    [System.Management.Automation.CompletionResultType]::ProviderContainer,
                    $d.Name
                )
            }
            return
        }

        $candidates = @()
        $invokeArgs = @("__complete")
        foreach ($arg in $priorArgs) {
            $invokeArgs += $arg
        }
        $candidates = & $cli @invokeArgs 2>$null

        foreach ($line in $candidates) {
            $cand = ([string]$line).Trim()
            if (-not $cand) {
                continue
            }
            if ($wordToComplete -and -not $cand.StartsWith($wordToComplete, [System.StringComparison]::OrdinalIgnoreCase)) {
                continue
            }
            [System.Management.Automation.CompletionResult]::new(
                $cand,
                $cand,
                [System.Management.Automation.CompletionResultType]::ParameterValue,
                $cand
            )
        }
    } catch {
        return
    } finally {
        $ErrorActionPreference = $prevEap
    }
}

Register-ArgumentCompleter -Native -CommandName gcage, glasscage, devc, gcage.cmd, glasscage.cmd, devc.cmd -ScriptBlock $script:__GcageCompletionBlock
