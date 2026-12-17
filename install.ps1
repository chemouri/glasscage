# Glasscage installer for Windows (PowerShell 5.1+ / 7+).
# Clones or updates the repository, checks prerequisites, and creates CLI shims in %LOCALAPPDATA%\glasscage\bin.
[CmdletBinding()]
param(
    [string]$Dir = (Join-Path $env:LOCALAPPDATA "glasscage\repo"),
    [string]$Ref = "main",
    [string]$Repo = "https://github.com/chemouri/glasscage.git",
    [switch]$NoDeps
)

$ErrorActionPreference = "Stop"

function Write-Info([string]$Msg) { Write-Host "[install] $Msg" }
function Write-Warn([string]$Msg) { Write-Warning "[install] $Msg" }

if (-not (Get-Command git -ErrorAction SilentlyContinue)) {
    throw "Git is required to install Glasscage. Install Git for Windows (https://git-scm.com/ or 'winget install Git.Git') and re-run."
}

# Clone or update repo
if (Test-Path (Join-Path $Dir ".git")) {
    Write-Info "Updating existing checkout in $Dir (ref: $Ref)..."
    git -C $Dir fetch --depth 1 origin $Ref
    git -C $Dir checkout -q $Ref 2>$null
    git -C $Dir pull --ff-only origin $Ref
} else {
    if ((Test-Path $Dir) -and ((Get-ChildItem -Force $Dir | Measure-Object).Count -gt 0)) {
        throw "$Dir already exists and is not a git repository. Pass -Dir <path> to pick another folder."
    }
    $parent = Split-Path -Parent $Dir
    if ($parent -and -not (Test-Path $parent)) {
        New-Item -ItemType Directory -Force -Path $parent | Out-Null
    }
    Write-Info "Cloning Glasscage into $Dir..."
    git clone --depth 1 --branch $Ref $Repo $Dir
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

$gitBash = @(
    (Join-Path $env:ProgramFiles "Git\bin\bash.exe"),
    (Join-Path ${env:ProgramFiles(x86)} "Git\bin\bash.exe"),
    (Join-Path $env:LOCALAPPDATA "Programs\Git\bin\bash.exe")
) | Where-Object { $_ -and (Test-Path $_) } | Select-Object -First 1

# Create .cmd shims in %LOCALAPPDATA%\glasscage\bin
$binDir = Join-Path $env:LOCALAPPDATA "glasscage\bin"
New-Item -ItemType Directory -Force -Path $binDir | Out-Null
$scriptUnix = ($Dir -replace '\\', '/') + "/scripts/gcage"

foreach ($name in $cliNames) {
    $shimPath = Join-Path $binDir "$name.cmd"
    $shimLines = @(
        "@echo off",
        "setlocal",
        "set REPO_DIR=$Dir",
        "where wsl.exe >nul 2>nul",
        "if %ERRORLEVEL%==0 (",
        "  wsl.exe -l -q >nul 2>nul",
        "  if %ERRORLEVEL%==0 (",
        "    for /f `"delims=`" %%P in ('wsl.exe wslpath -a `"%REPO_DIR%`" 2^>nul') do set WSL_REPO=%%P",
        "    if defined WSL_REPO if `"%WSL_REPO:~0,1%`"==`"/`" (",
        "      wsl.exe bash -lc `"'%WSL_REPO%/scripts/gcage' `"$`@`"`" -- %*",
        "      exit /b %ERRORLEVEL%",
        "    )",
        "  )",
        ")",
        "if exist `"$gitBash`" (",
        "  `"$gitBash`" `"$scriptUnix`" %*",
        "  exit /b %ERRORLEVEL%",
        ")",
        "echo Glasscage requires a working WSL2 distribution or Git Bash to run scripts/gcage. 1>&2",
        "exit /b 1"
    )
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
    $missing.Add("WSL2 Linux distribution ('wsl --install') or Git Bash (included with Git for Windows)")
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
                & py -3 -c "import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)" *> $null
            } else {
                & python -c "import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)" *> $null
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
    $missing.Add("Python 3.10+ (needed for the local Control Panel: https://www.python.org/downloads/ or 'winget install Python.Python.3.12')")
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
    Write-Warn "Missing dependencies — install these before building the container:"
    foreach ($m in $missing) { Write-Host "  - $m" }
    Write-Host ""
}
Write-Host "Next steps (in order):"
Write-Host "  cd `"$Dir`""
Write-Host "  docker info             # If this fails, install or start Docker before continuing"
Write-Host "  $($brand.BRAND_CLI) profile lean    # Pick the minimal preset before the first build"
Write-Host "  $($brand.BRAND_CLI) up              # Build and start once all prerequisites are ready"
Write-Host "  $($brand.BRAND_CLI)                 # Open the local Web Control Panel"
