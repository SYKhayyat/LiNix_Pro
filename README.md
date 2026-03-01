# LiNix - Declarative Package Manager

A cross-platform tool to manage packages across multiple package managers declaratively. Keep your software environment consistent across all your machines.

## Table of Contents

1. [What is LiNix?](#what-is-linx)
2. [Why Use LiNix?](#why-use-linx)
3. [Installation](#installation)
4. [Quick Start](#quick-start)
5. [Configuration](#configuration)
6. [Commands](#commands)
7. [Supported Package Managers](#supported-package-managers)
8. [GitHub Releases](#github-releases)
9. [Troubleshooting](#troubleshooting)

---

## What is LiNix?

LiNix is a **declarative package manager** - you define what packages you want, and LiNix makes sure they're installed.

Think of it like a shopping list for your software:
- You write down what you want (the config)
- LiNix checks what's currently installed
- LiNix installs what's missing and removes what shouldn't be there

### The Problem It Solves

If you use multiple computers or reinstall Linux often, you probably:
- Manually remember which packages you need
- Spend time reinstalling the same apps each time
- Have different software on different machines

LiNix solves this by letting you declare your software once, then sync all your machines to match.

---

## Why Use LiNix?

| Feature | Benefit |
|---------|---------|
| **Multi-backend** | Use apt, pacman, pip, npm, brew, and more - all in one config |
| **Cross-distro** | Works on Debian, Arch, Fedora, macOS (via brew) |
| **Hostname-specific** | Install different packages on laptop vs desktop |
| **Hooks** | Run custom commands before/after installing packages |
| **Dry-run** | Test changes safely before applying them |
| **GitHub releases** | Install binaries directly from GitHub |

---

## Installation

### Prerequisites

LiNix requires:
- **Python 3.8+** (Python 3.11+ recommended for native TOML support; older versions need `tomli` package)
- At least one package manager installed (apt, pacman, brew, etc.)

### Step 1: Clone or Download

```bash
git clone https://github.com/yourusername/linix.git
cd linix
```

### Step 2: Run Setup

```bash
chmod +x setup.sh
./setup.sh setup
```

This will:
- Detect your system's package manager
- Install Python 3 if missing
- Make the scripts executable

---

## Quick Start

### Step 1: Create Your First Group

Create a file named `groups/main.txt`:

```ini
# groups/main.txt
# My essential packages

[apt]
vim
git
curl
wget
tmux

[pip]
httpie
black

[npm]
typescript
neovim
```

### Step 2: Preview What Would Happen

```bash
./setup.sh sync --dry-run
```

This shows what would be installed without making any changes.

### Step 3: Actually Install

```bash
./setup.sh sync
```

You'll be prompted to confirm. Answer `y` to proceed.

### Step 4: Keep In Sync

Whenever you want to update your machines:

```bash
./setup.sh sync
```

That's it! LiNix will:
- Install any new packages you've added
- Remove any packages you've deleted from your config
- Leave unchanged packages alone

---

## Configuration

### config.toml

The main configuration file. Here's a complete example:

```toml
# LiNix Configuration File

# Which package managers to use
enabled_backends = ["apt", "pacman", "flatpak", "npm", "pip", "poetry", "brew", "github"]

# Hostname-specific packages (install only on matching machine)
[hostname_groups]
workstation = ["vim", "git"]
laptop = ["bluetooth", "NetworkManager"]

# Hooks - run commands before/after installing packages
[groups.base]
before_install = { "vim" = "echo 'Installing vim...'" }
after_install = { "vim" = "systemctl enable vim" }
```

#### config.toml Options

| Option | Description | Default |
|--------|-------------|---------|
| `enabled_backends` | List of package managers to manage | All supported backends |
| `hostname_groups` | Machine-specific package lists | `{}` |
| `groups.*.before_install` | Commands to run before installing a package | `{}` |
| `groups.*.after_install` | Commands to run after installing a package | `{}` |

---

### Group Files

Group files define which packages to install. They're stored in the `groups/` directory.

#### File Format

```ini
# This is a comment - ignored by LiNix

[backend_name]
package1
package2
package3

[another_backend]
package4
package5
```

#### Creating a New Group

1. Create a file in `groups/` directory
2. Name it something descriptive (e.g., `devel.txt`, `graphics.txt`)
3. Add your packages under the appropriate `[backend]` header

#### Example: groups/devel.txt

```ini
# Development tools

[apt]
build-essential
python3
nodejs
npm

[pacman]
base-devel
python
nodejs

[npm]
typescript
neovim
prettier

[pip]
black
flake8
isort

[poetry]
poethepoet
pytest

[cargo]
starship
bat
```

---

## Commands

### sync

Synchronize your system to match your configuration.

```bash
./setup.sh sync              # Sync all backends
./setup.sh sync --backend pip    # Sync only pip packages
./setup.sh sync --dry-run    # Preview without making changes
./setup.sh sync --yes        # Skip confirmation prompts
```

**What it does:**
1. Reads your group files
2. Compares against installed packages
3. Shows what would be installed/removed
4. Asks for confirmation (unless `--yes`)
5. Installs missing and removes extra packages

---

### clean

Remove packages that aren't in your configuration.

```bash
./setup.sh clean             # Clean all backends
./setup.sh clean --backend npm   # Clean only npm
./setup.sh clean --yes       # Don't ask for confirmation
```

**Use with caution!** This will remove packages not listed in your config.

---

### unmanaged

List packages that are installed but not in your configuration.

```bash
./setup.sh unmanaged         # Show all unmanaged packages
./setup.sh unmanaged --backend pip  # Show only pip
```

This helps you discover packages you've installed manually that LiNix doesn't know about.

---

### orphans

Remove orphaned dependencies (packages that were installed as dependencies but are no longer needed).

```bash
./setup.sh orphans           # Clean orphans from all backends
./setup.sh orphans --backend apt   # Only apt orphans
```

---

### Bloatware Removal

LiNix can remove bloatware (unwanted pre-installed software) using the `--remove-bloatware` flag.

#### Step 1: Create bloatware.txt

Create a file named `bloatware.txt` in the same directory:

```ini
# bloatware.txt
# List packages you want to remove

[apt]
snapd
libreoffice

[snap]
firefox
vlc

# Or without specifying backend (LiNix will auto-detect)
firefox
thunderbird
```

**Format:**
- Use `[backend]` header to explicitly specify which package manager to use
- Or list packages without header for auto-detection
- Lines starting with `#` are comments

#### Step 2: Run Sync with Bloatware Removal

```bash
./setup.sh sync --remove-bloatware          # Sync and remove bloatware
./setup.sh sync --remove-bloatware --dry-run  # Preview what would be removed
./setup.sh sync --remove-bloatware --yes     # Skip confirmation
```

---

### setup

Initial setup and dependency installation.

```bash
./setup.sh setup
```

---

## Supported Package Managers

| Backend | Install Command | Remove Command | Notes |
|---------|-----------------|----------------|-------|
| **apt** | `apt install` | `apt remove` | Debian, Ubuntu, Linux Mint |
| **pacman** | `pacman -S` | `pacman -R` | Arch Linux, Manjaro |
| **zypper** | `zypper install` | `zypper remove` | openSUSE |
| **dnf** | `dnf install` | `dnf remove` | Fedora, RHEL, CentOS |
| **apk** | `apk add` | `apk del` | Alpine Linux |
| **flatpak** | `flatpak install` | `flatpak remove` | Universal Linux apps |
| **snap** | `snap install` | `snap remove` | System snapd |
| **npm** | `npm install -g` | `npm uninstall -g` | Node.js packages |
| **yarn** | `yarn global add` | `yarn global remove` | Node.js packages |
| **bun** | `bun add -g` | `bun remove -g` | JavaScript runtime |
| **pip** | `pip install --user` | `pip uninstall` | Python packages |
| **pipx** | `pipx install` | `pipx uninstall` | Isolated Python tools |
| **poetry** | `poetry self add` | `poetry self remove` | Python tools (plugins) |
| **cargo** | `cargo install` | `cargo uninstall` | Rust crates |
| **gem** | `gem install` | `gem uninstall` | Ruby gems |
| **composer** | `composer global require` | `composer global remove` | PHP packages |
| **go** | `go install` | Remove binary | Go tools |
| **brew** | `brew install` | `brew uninstall` | macOS/Linux (homebrew-core) |
| **github** | Download + install | Remove files | Install from GitHub releases |

**Note:** User-level package managers (npm, pip, pipx, poetry, etc.) do not require sudo. System package managers (apt, pacman, etc.) require root privileges - LiNix will use sudo automatically.

---

## GitHub Releases

LiNix can install packages directly from GitHub releases.

### Format

**Auto-latest (recommended):**
```ini
[github]
# Specify repo URL + asset type, LiNix fetches latest release automatically
# Updates to newest version on every sync
starship = "https://github.com/starship/starship" {"type": "tarball"}
vlc = "https://github.com/videolan/vlc" {"type": "appimage"}
```

**Exact URL (specific version):**
```ini
[github]
# Pin to specific version - won't update automatically
starship = "https://github.com/starship/starship/releases/download/v1.16.0/starship-x86_64-unknown-linux-musl.tar.gz"
```

**Full config:**
```ini
[github]
vlc = "https://get.videolan.org/vlc/3.0.18/linux/VLC-3.0.18.x86_64.AppImage" {"type": "appimage", "path": "/usr/local/bin"}
```

### How Auto-Latest Works

1. User specifies: repo URL + asset type (e.g., `{"type": "tarball"}`)
2. LiNix calls GitHub API to fetch latest release
3. Finds asset matching the type
4. Downloads and installs it
5. On next sync, checks for newer version and updates

### Supported Types

| Type | Description |
|------|-------------|
| `deb` | Debian package |
| `rpm` | RPM package |
| `tarball` | Tar.gz / tarball archive |
| `appimage` | AppImage executable |
| `snap` | Snap package |
| `zip` | ZIP archive |

### Allowed Install Paths

For security, GitHub packages can only be installed to:
- `/usr/local/bin`
- `/opt/bin`
- `/opt/applications`
- `~/.local/bin`

### Tracking

GitHub-installed packages are tracked in `githubInstalled.txt` with the format:
```
package_name=actual_filename
```

---

## Troubleshooting

### "Command not found" errors

Make sure the package manager is installed:
```bash
command -v apt
command -v pip
```

### "config.toml not found"

LiNix will work with defaults, but you can create a minimal config:

```toml
enabled_backends = ["apt"]
```

### Permission errors

System package managers need root. LiNix will prompt for sudo or you can run with sudo:
```bash
sudo ./setup.sh sync
```

### Dry run first

Always test with `--dry-run` before making changes:
```bash
./setup.sh sync --dry-run
```

---

## File Structure

```
linix/
├── config.toml           # Main configuration
├── setup.sh             # Bash entry point
├── declareApps.py       # Main Python script
├── bloatware.txt        # Bloatware to remove (optional)
├── groups/              # Package group files
│   ├── base.txt         # Essential packages
│   ├── devel.txt        # Development tools
│   └── ...
├── appsToInstall.txt    # Simple package list (legacy)
├── githubInstalled.txt  # Tracks GitHub-installed packages
└── otherApps.sh         # Place for manual notes
```

---

## Security

LiNix includes several security measures:
- **Path validation**: GitHub packages can only be installed to allowed directories
- **Hook validation**: Dangerous hook patterns are blocked
- **Atomic writes**: Config files are written atomically to prevent corruption

---

## License

MIT License - feel free to use and modify.
