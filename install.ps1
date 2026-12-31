# Glasscage installer for Windows (PowerShell 5.1+ / 7+).
# Clones or updates the repository, checks prerequisites, and creates CLI shims in %LOCALAPPDATA%\glasscage\bin.
[CmdletBinding()]
param(
    [string]$Dir = (Join-Path $env:LOCALAPPDATA "glasscage\repo"),
    [string]$Ref = $(if ($env:GLASSCAGE_REF) { $env:GLASSCAGE_REF } else { "latest" }),
    [string]$Repo = "https://github.com/chemouri/glasscage.git",
    [switch]$NoDeps,
    [switch]$Force
)

$ErrorActionPreference = "Stop"

function Write-Info([string]$Msg) { Write-Host "[install] $Msg" }
function Write-Warn([string]$Msg) { Write-Warning "[install] $Msg" }

if (-not (Get-Command git -ErrorAction SilentlyContinue)) {
    throw "Git is required to install Glasscage. Install full Git for Windows ('winget install --id Git.Git -e --source winget' or https://git-scm.com/download/win) and re-run."
}

function Resolve-TargetRef([string]$RequestedRef, [string]$RepoUrl) {
    if ([string]::IsNullOrWhiteSpace($RequestedRef) -or $RequestedRef -eq "latest") {
        $rawTags = @(git ls-remote --tags --refs --sort=-v:refname $RepoUrl "v[0-9]*.[0-9]*.[0-9]*" 2>$null)
        foreach ($line in $rawTags) {
            if ($line -match 'refs/tags/(\S+)$') {
                $tag = $Matches[1]
                if ($tag -match '^v\d+\.\d+\.\d+$') {
                    return $tag
                }
            }
        }
        Write-Warn "No stable release tag found in $RepoUrl; falling back to 'main'."
        return "main"
    }
    return $RequestedRef
}

$resolvedRef = Resolve-TargetRef $Ref $Repo
$isSha = ($resolvedRef -match '^[0-9a-fA-F]{7,40}$')
$isTag = $false
if (-not $isSha) {
    $tagCheck = @(git ls-remote --tags --refs $Repo "refs/tags/$resolvedRef" 2>$null)
    $isTag = ($LASTEXITCODE -eq 0 -and $tagCheck.Count -gt 0)
}

function Test-CheckoutSafeToUpdate([string]$RepoDir, [string]$TargetRef, [string]$FetchSha, [bool]$TargetIsSha, [bool]$TargetIsTag, [string]$OldOriginSha = "") {
    $prevEap = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    try {
        $isShallow = ((git -C $RepoDir rev-parse --is-shallow-repository 2>$null) | Out-String).Trim()
        $curBranch = ((git -C $RepoDir symbolic-ref --short -q HEAD 2>$null) | Out-String).Trim()
        if ($LASTEXITCODE -ne 0) { $curBranch = "" }
        $headSha = ((git -C $RepoDir rev-parse --verify -q HEAD 2>$null) | Out-String).Trim()
        if ($LASTEXITCODE -ne 0) { $headSha = "" }

        if (-not $TargetIsSha -and -not $TargetIsTag) {
            git -C $RepoDir show-ref --verify --quiet "refs/heads/$TargetRef" 2>$null
            if ($LASTEXITCODE -eq 0) {
                $branchSha = ((git -C $RepoDir rev-parse "refs/heads/$TargetRef" 2>$null) | Out-String).Trim()
                git -C $RepoDir merge-base --is-ancestor $branchSha $FetchSha 2>$null
                $isAnc = ($LASTEXITCODE -eq 0)
                if ($branchSha -ne $FetchSha -and -not $isAnc) {
                    if ($isShallow -ne "true" -or $branchSha -ne $OldOriginSha) {
                        $ahead = ((git -C $RepoDir rev-list --count "$FetchSha..refs/heads/$TargetRef" 2>$null) | Out-String).Trim()
                        if ($LASTEXITCODE -ne 0 -or [string]::IsNullOrWhiteSpace($ahead)) { $ahead = "1" }
                        throw "$RepoDir branch '$TargetRef' has $ahead local commit(s) not on origin/$TargetRef. Re-run with -Force to discard."
                    }
                }
            }
        }

        if (-not $headSha) { return }
        git -C $RepoDir merge-base --is-ancestor $headSha $FetchSha 2>$null
        if ($headSha -eq $FetchSha -or $LASTEXITCODE -eq 0) { return }

        if ($curBranch) {
            if (-not $TargetIsSha -and -not $TargetIsTag -and $curBranch -eq $TargetRef) { return }
            $upstreamRef = ((git -C $RepoDir rev-parse --verify -q "@{u}" 2>$null) | Out-String).Trim()
            if ($LASTEXITCODE -ne 0 -or -not $upstreamRef) {
                $upstreamRef = ((git -C $RepoDir rev-parse --verify -q "refs/remotes/origin/$curBranch" 2>$null) | Out-String).Trim()
                if ($LASTEXITCODE -ne 0) { $upstreamRef = "" }
            }
            if ($upstreamRef) {
                $upSha = ((git -C $RepoDir rev-parse --verify -q $upstreamRef 2>$null) | Out-String).Trim()
                git -C $RepoDir merge-base --is-ancestor $headSha $upSha 2>$null
                $onUp = ($LASTEXITCODE -eq 0)
                if ($headSha -ne $upSha -and -not $onUp) {
                    throw "$RepoDir branch '$curBranch' has local commit(s) not on its upstream. Re-run with -Force to discard."
                }
            } else {
                throw "$RepoDir is on local branch '$curBranch' with local commit(s) and no matching upstream. Re-run with -Force to discard."
            }
        } else {
            $tagsAtHead = @(git -C $RepoDir tag --points-at HEAD 2>$null | Where-Object { $_ })
            if ($tagsAtHead.Count -gt 0) { return }
            $remoteRefs = @(git -C $RepoDir for-each-ref --format="%(objectname)" refs/remotes/origin 2>$null)
            if ($remoteRefs -contains $headSha) { return }
            $shortSha = $headSha.Substring(0, [Math]::Min(7, $headSha.Length))
            throw "$RepoDir is at detached HEAD ($shortSha) with local commit(s). Re-run with -Force to discard."
        }
    } finally {
        $ErrorActionPreference = $prevEap
    }
}

# Clone or update repo
if (Test-Path (Join-Path $Dir ".git")) {
    if (-not $Force) {
        $dirty = @(git -C $Dir status --porcelain 2>$null)
        if ($LASTEXITCODE -eq 0 -and $dirty.Count -gt 0) {
            throw "$Dir has uncommitted local changes. Commit/stash them or re-run with -Force."
        }
    }
    Write-Info "Updating existing checkout in $Dir (ref: $resolvedRef)..."
    if ($isSha) {
        git -C $Dir fetch --depth 1 origin $resolvedRef
        $fetchSha = (git -C $Dir rev-parse FETCH_HEAD)
        if (-not $Force) { Test-CheckoutSafeToUpdate $Dir $resolvedRef $fetchSha $isSha $isTag }
        git -C $Dir -c advice.detachedHead=false checkout -q --detach $fetchSha
    } elseif ($isTag) {
        git -C $Dir fetch --depth 1 origin "refs/tags/$resolvedRef:refs/tags/$resolvedRef"
        $fetchSha = (git -C $Dir rev-parse "refs/tags/$resolvedRef^{commit}")
        if (-not $Force) { Test-CheckoutSafeToUpdate $Dir $resolvedRef $fetchSha $isSha $isTag }
        git -C $Dir -c advice.detachedHead=false checkout -q --detach "refs/tags/$resolvedRef"
    } else {
        $prevOriginSha = (git -C $Dir rev-parse --verify -q "refs/remotes/origin/$resolvedRef" 2>$null)
        if ($LASTEXITCODE -ne 0) { $prevOriginSha = "" }
        git -C $Dir fetch --depth 1 origin $resolvedRef
        $fetchSha = (git -C $Dir rev-parse FETCH_HEAD)
        if (-not $Force) { Test-CheckoutSafeToUpdate $Dir $resolvedRef $fetchSha $isSha $isTag $prevOriginSha }
        git -C $Dir checkout -q -B $resolvedRef $fetchSha
        git -C $Dir update-ref "refs/remotes/origin/$resolvedRef" $fetchSha
    }
} else {
    if ((Test-Path $Dir) -and ((Get-ChildItem -Force $Dir | Measure-Object).Count -gt 0)) {
        throw "$Dir already exists and is not a git repository. Pass -Dir <path> to pick another folder."
    }
    $parent = Split-Path -Parent $Dir
    if ($parent -and -not (Test-Path $parent)) {
        New-Item -ItemType Directory -Force -Path $parent | Out-Null
    }
    Write-Info "Cloning Glasscage ($resolvedRef) into $Dir..."
    if ($isSha) {
        git init -q $Dir
        git -C $Dir remote add origin $Repo
        git -C $Dir fetch --depth 1 origin $resolvedRef
        git -C $Dir -c advice.detachedHead=false checkout -q --detach FETCH_HEAD
    } else {
        git clone -c advice.detachedHead=false --depth 1 --branch $resolvedRef $Repo $Dir
    }
}

# Read single-source-of-truth CLI names from .devcontainer/brand.env (+ optional brand.local.env)
function Read-BrandEnv([string]$RepoPath) {
    $cfg = @{
        BRAND_NAME    = "Glasscage"
        BRAND_CLI     = "gcage"
        BRAND_ALIASES = "glasscage devc"
    }
    foreach ($rel in @(".devcontainer\brand.env", ".devcontainer\brand.local.env")) {
        $file = Join-Path $RepoPath $rel
        if (Test-Path $file) {
            foreach ($line in Get-Content $file) {
                $trim = $line.Trim()
                if (-not $trim -or $trim.StartsWith("#")) { continue }
                if ($trim -match '^([A-Z0-9_]+)=(.*)$') {
                    $k = $Matches[1]
                    $v = $Matches[2].Trim()
                    if (($v.StartsWith('"') -and $v.EndsWith('"')) -or ($v.StartsWith("'") -and $v.EndsWith("'"))) {
                        $v = $v.Substring(1, $v.Length - 2)
                    }
                    $cfg[$k] = $v
                }
            }
        }
    }
    return $cfg
}

$brand = Read-BrandEnv $Dir
$cliNames = New-Object System.Collections.Generic.List[string]
if ($brand.BRAND_CLI) { $cliNames.Add($brand.BRAND_CLI) }
if ($brand.BRAND_ALIASES) {
    foreach ($a in ($brand.BRAND_ALIASES -split '\s+')) {
        if ($a -and -not $cliNames.Contains($a)) { $cliNames.Add($a) }
    }
}

# Detect shell runner (working WSL2 distro preferred, Git Bash fallback).
# Do not treat the bare Windows wsl.exe stub as a working WSL2 distro.
$hasWslCmd = [bool](Get-Command wsl.exe -ErrorAction SilentlyContinue)
$hasWslDistro = $false
if ($hasWslCmd) {
    try {
        $distros = @(wsl.exe -l -q 2>$null | ForEach-Object { ($_ -replace "`0", "").Trim() } | Where-Object { $_ })
        if ($LASTEXITCODE -eq 0 -and $distros.Count -gt 0) {
            $hasWslDistro = $true
        }
    } catch {
        $hasWslDistro = $false
    }
}

$gitBashCandidates = New-Object System.Collections.Generic.List[string]
if ($env:ProgramFiles) {
    $gitBashCandidates.Add((Join-Path $env:ProgramFiles "Git\bin\bash.exe"))
}
if (${env:ProgramFiles(x86)}) {
    $gitBashCandidates.Add((Join-Path ${env:ProgramFiles(x86)} "Git\bin\bash.exe"))
}
if ($env:LOCALAPPDATA) {
    $gitBashCandidates.Add((Join-Path $env:LOCALAPPDATA "Programs\Git\bin\bash.exe"))
}
$gitCmd = Get-Command git -ErrorAction SilentlyContinue
if ($gitCmd -and $gitCmd.Source) {
    $gitBinDir = Split-Path -Parent $gitCmd.Source
    $gitRoot = Split-Path -Parent $gitBinDir
    if ($gitRoot) {
        $gitBashCandidates.Add((Join-Path $gitRoot "bin\bash.exe"))
        $gitBashCandidates.Add((Join-Path $gitRoot "usr\bin\bash.exe"))
    }
}
$gitBash = $gitBashCandidates | Where-Object { $_ -and (Test-Path $_) } | Select-Object -First 1

# Create .cmd shims in %LOCALAPPDATA%\glasscage\bin
$binDir = Join-Path $env:LOCALAPPDATA "glasscage\bin"
New-Item -ItemType Directory -Force -Path $binDir | Out-Null
$scriptUnix = ($Dir -replace '\\', '/') + "/scripts/gcage"

foreach ($name in $cliNames) {
    $shimPath = Join-Path $binDir "$name.cmd"
    $shimLines = New-Object System.Collections.Generic.List[string]
    @(
        "@echo off",
        "setlocal",
        "set `"REPO_DIR=$Dir`"",
        "set `"SCRIPT_UNIX=$scriptUnix`"",
        "where wsl.exe >nul 2>nul",
        "if errorlevel 1 goto :try_git_bash",
        "wsl.exe -l -q >nul 2>nul",
        "if errorlevel 1 goto :try_git_bash",
        "set `"WSL_REPO=`"",
        "for /f `"delims=`" %%P in ('wsl.exe wslpath -a `"%REPO_DIR%`" 2^>nul') do set `"WSL_REPO=%%P`"",
        "if not defined WSL_REPO goto :try_git_bash",
        "if not `"%WSL_REPO:~0,1%`"==`"/`" goto :try_git_bash",
        "wsl.exe -- bash -c `"repo=\`"`$1\`"; shift; exec \`"`$repo/scripts/gcage\`" \`"`$@\`"`" _ `"%WSL_REPO%`" %*",
        "exit /b %ERRORLEVEL%",
        ":try_git_bash",
        "set `"GIT_BASH=`""
    ) | ForEach-Object { $shimLines.Add($_) }
    if ($gitBash) {
        $shimLines.Add("if exist `"$gitBash`" set `"GIT_BASH=$gitBash`"")
    }
    @(
        "if not defined GIT_BASH if defined ProgramFiles if exist `"%ProgramFiles%\Git\bin\bash.exe`" set `"GIT_BASH=%ProgramFiles%\Git\bin\bash.exe`"",
        "if not defined GIT_BASH if defined ProgramFiles(x86) if exist `"%ProgramFiles(x86)%\Git\bin\bash.exe`" set `"GIT_BASH=%ProgramFiles(x86)%\Git\bin\bash.exe`"",
        "if not defined GIT_BASH if defined LOCALAPPDATA if exist `"%LOCALAPPDATA%\Programs\Git\bin\bash.exe`" set `"GIT_BASH=%LOCALAPPDATA%\Programs\Git\bin\bash.exe`"",
        "if defined GIT_BASH goto :run_git_bash",
        "echo [$($brand.BRAND_CLI)] Neither a working WSL2 distribution nor Git Bash was found. 1>&2",
        "echo [$($brand.BRAND_CLI)] Install one of the following, then re-run this command: 1>&2",
        "echo [$($brand.BRAND_CLI)]   - WSL2 (recommended):  wsl --install 1>&2",
        "echo [$($brand.BRAND_CLI)]   - Git for Windows:     winget install --id Git.Git -e --source winget 1>&2",
        "echo [$($brand.BRAND_CLI)]                          (https://git-scm.com/download/win) 1>&2",
        "echo [$($brand.BRAND_CLI)] Note: MinGit does not include bash.exe; install full Git for Windows. 1>&2",
        "exit /b 1",
        ":run_git_bash",
        "`"%GIT_BASH%`" `"%SCRIPT_UNIX%`" %*",
        "exit /b %ERRORLEVEL%"
    ) | ForEach-Object { $shimLines.Add($_) }
    Set-Content -Path $shimPath -Value $shimLines -Encoding Ascii
    Write-Info "Linked $name -> $shimPath"
}

# Add binDir to User PATH if missing
$userPath = [Environment]::GetEnvironmentVariable("Path", "User")
$pathEntries = if ($userPath) { $userPath -split ';' } else { @() }
if (-not ($pathEntries -contains $binDir)) {
    $newPath = if ($userPath) { "$userPath;$binDir" } else { $binDir }
    [Environment]::SetEnvironmentVariable("Path", $newPath, "User")
    $env:Path = "$env:Path;$binDir"
    Write-Info "Added $binDir to your user PATH (open a new terminal if commands are not picked up immediately)."
}

# Check prerequisites and prompt for anything missing
$missing = New-Object System.Collections.Generic.List[string]

if (-not $hasWslDistro -and -not $gitBash) {
    $missing.Add("WSL2 Linux distribution (recommended: 'wsl --install') or full Git for Windows with Git Bash ('winget install --id Git.Git -e --source winget' or https://git-scm.com/download/win; note: MinGit does not include bash.exe)")
} elseif (-not $hasWslDistro) {
    Write-Warn "No WSL2 Linux distribution is installed (falling back to Git Bash; WSL2 is recommended: 'wsl --install')."
}

if (-not (Get-Command docker -ErrorAction SilentlyContinue)) {
    $missing.Add("Docker Desktop with WSL2 backend (https://www.docker.com/products/docker-desktop/ or 'winget install Docker.DockerDesktop')")
} else {
    docker info *> $null
    if ($LASTEXITCODE -ne 0) {
        Write-Warn "Docker is installed, but the daemon is not running yet. Start Docker Desktop before running '$($brand.BRAND_CLI) up'."
    }
}

$hasPython = $false
foreach ($pyCmd in @("python", "py")) {
    if (Get-Command $pyCmd -ErrorAction SilentlyContinue) {
        try {
            if ($pyCmd -eq "py") {
                & py -3 -c "import sys; sys.exit(0 if sys.version_info >= (3, 9) else 1)" *> $null
            } else {
                & python -c "import sys; sys.exit(0 if sys.version_info >= (3, 9) else 1)" *> $null
            }
            if ($LASTEXITCODE -eq 0) {
                $hasPython = $true
                break
            }
        } catch {
            # Ignore Windows Store alias or broken stub
        }
    }
}
if (-not $hasPython) {
    $missing.Add("Python 3.9+ (needed for the local Control Panel: https://www.python.org/downloads/ or 'winget install Python.Python.3.12')")
}

if (-not (Get-Command devcontainer -ErrorAction SilentlyContinue)) {
    if (-not $NoDeps -and (Get-Command npm -ErrorAction SilentlyContinue)) {
        Write-Info "Installing @devcontainers/cli via npm..."
        npm install -g @devcontainers/cli | Out-Null
        if ($LASTEXITCODE -ne 0) {
            Write-Warn "Could not install @devcontainers/cli automatically."
            $missing.Add("@devcontainers/cli  ->  npm install -g @devcontainers/cli")
        }
    } elseif (-not (Get-Command node -ErrorAction SilentlyContinue) -or -not (Get-Command npm -ErrorAction SilentlyContinue)) {
        $missing.Add("Node.js 20+ & npm (required for @devcontainers/cli: https://nodejs.org/ or 'winget install OpenJS.NodeJS.LTS')")
        $missing.Add("@devcontainers/cli  ->  npm install -g @devcontainers/cli")
    } else {
        $missing.Add("@devcontainers/cli  ->  npm install -g @devcontainers/cli (requires Node.js 20+)")
    }
}

Write-Host ""
Write-Info "$($brand.BRAND_NAME) is installed at $Dir"
if ($missing.Count -gt 0) {
    Write-Warn "Missing dependencies -- install these before building the container:"
    foreach ($m in $missing) { Write-Host "  - $m" }
    if (-not $hasWslDistro -and -not $gitBash) {
        Write-Host ""
        Write-Info "CLI shims are already installed in $binDir and will auto-detect WSL2 or Git Bash once installed (no need to re-run install.ps1)."
    }
    Write-Host ""
}
Write-Host "Next steps (in order):"
Write-Host "  cd `"$Dir`""
Write-Host "  docker info             # If this fails, install or start Docker before continuing"
Write-Host "  $($brand.BRAND_CLI) profile lean    # Pick the minimal preset before the first build"
Write-Host "  $($brand.BRAND_CLI) up              # Build and start once all prerequisites are ready"
Write-Host "  $($brand.BRAND_CLI)                 # Open the local Web Control Panel"
