# Windows & WSL2 Setup and Troubleshooting

Glasscage runs a Linux devcontainer on top of Docker. On Windows, you can drive
`gcage` from PowerShell (via [`install.ps1`](../../install.ps1)), **WSL2**,
or **Git Bash**.

## Choosing WSL2 vs Git Bash

| Option | Recommended | Best for | Trade-offs |
| --- | --- | --- | --- |
| **WSL2 (Ubuntu)** | Yes | Daily use, fast file I/O, bash scripts, completions, Python tooling | Requires enabling WSL2 and Docker Desktop WSL integration |
| **Git Bash** | Fallback | Quick one-off runs without installing a Linux distro | Slower path translation (`MSYS`), occasional quoting/TTY differences, no native ext4 repo storage |

Use **WSL2** whenever possible. All launcher and controller scripts behave the
same way they do on native Linux, and keeping your checkout inside the WSL2
filesystem avoids Windows filesystem bridge overhead.

## Installing with `install.ps1`

From PowerShell:

```powershell
irm https://raw.githubusercontent.com/chemouri/glasscage/main/install.ps1 | iex
```

By default, `install.ps1` checks out the latest stable release tag (`vX.Y.Z`).
To install unreleased `main` or a specific tag/commit SHA:

```powershell
$env:GLASSCAGE_REF = "main"
irm https://raw.githubusercontent.com/chemouri/glasscage/main/install.ps1 | iex
```

To avoid overwriting a checkout with local modifications or unpushed commits,
the installer stops unless you explicitly pass `-Force` (when running a saved
copy of `install.ps1`).

## Enabling Docker Desktop WSL2 Integration

1. Install **Docker Desktop for Windows** and confirm it uses the **WSL2
   backend** (*Settings -> General -> Use the WSL2 based engine*).
2. Enable integration for your Linux distribution (*Settings -> Resources ->
   WSL Integration -> Enable integration with my default WSL distro*, or toggle
   your specific distro such as Ubuntu).
3. Click **Apply & Restart**.
4. Inside your WSL2 terminal, verify the daemon is reachable:

```bash
docker info
docker context ls
```

If `docker info` reports that the daemon cannot be reached or the `docker`
command is not found inside WSL2, re-check the distro toggle in Docker Desktop
and open a new WSL2 terminal.

## Recommended First Build inside WSL2

Keep the repository on the Linux ext4 filesystem (`~`), install `gcage`, and
optionally select the smaller `lean` profile before your first build:

```bash
git clone https://github.com/chemouri/glasscage.git ~/glasscage
cd ~/glasscage
./scripts/gcage self-install
gcage profile lean    # Optional: faster, smaller first image
gcage up
gcage status
```

See [Safe Rebuild & Recovery](rebuild.md) for how rebuilds preserve logins and
roll back on failure.

## Common Pitfalls

### Nested virtualization disabled (`VirtualizationFirmwareEnabled: False`)

Cloud Windows VMs and some locked-down laptops disable hardware virtualization
or nested virtualization, which prevents Docker Desktop's local WSL2 backend
from starting. Check from PowerShell:

```powershell
(Get-CimInstance Win32_Processor).VirtualizationFirmwareEnabled
```

If this returns `False` (and you cannot enable VT-x/AMD-V in BIOS or on the VM
host), run Glasscage on a native Linux Docker host instead, or point your local
CLI at a remote Docker daemon over SSH:

```bash
export DOCKER_HOST=ssh://user@remote-docker-host
docker info
```

Alternatively, register a reusable Docker context:

```bash
docker context create remote --docker "host=ssh://user@remote-docker-host"
docker context use remote
docker info
```

### Line endings (`CRLF` vs `LF`)

Shell scripts under `scripts/` and `.devcontainer/` require Unix `LF` line
endings. A Windows Git configuration with `core.autocrlf=true` can convert
them to `CRLF`, producing errors such as `\r: command not found`.

Configure Git before cloning inside WSL2 (or Git Bash):

```bash
git config --global core.autocrlf input
```

If you already cloned with `CRLF` endings, convert and re-checkout the working
tree:

```bash
git rm --cached -r .
git reset --hard
```

*(Only run `git reset --hard` when you have no uncommitted local changes.)*

### Workspace path performance (`/mnt/c/...` vs WSL2 ext4)

Avoid cloning Glasscage or storing heavily used linked repositories under
`/mnt/c/...` (or other mounted Windows drives). Accessing Windows NTFS files
from WSL2 crosses the 9P filesystem bridge, which slows down `git`, Docker
bind mounts, Python tooling, and build checks and can cause unexpected Unix
file-permission behavior (`0755` / `0600` modes).

Keep the checkout and working repositories inside your WSL2 home directory
(for example `~/glasscage` and `~/projects/<repo>`).

## PowerShell Tab Completion

If you invoke `gcage`, `glasscage`, or `devc` directly from Windows PowerShell
(via the `.cmd` shims created by `install.ps1`), you can enable tab completion
backed by `gcage __complete`:

```powershell
# Add to your PowerShell $PROFILE (for example: notepad $PROFILE)
. "$env:LOCALAPPDATA\glasscage\repo\scripts\gcage-completion.ps1"
```

If you cloned the repository to a custom directory, source
`<repo>\scripts\gcage-completion.ps1` from that path instead. Inside WSL2,
`./scripts/gcage self-install` configures bash, zsh, and fish completions
automatically.

