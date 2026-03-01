#!/usr/bin/env bash
set -e

show_help() {
    cat << EOF
LiNix - Declarative Package Manager

Usage: $(basename "$0") [command] [options]

Commands:
    sync        Synchronize packages to match config (default)
    clean       Remove unmanaged packages not in config
    unmanaged   List explicitly installed packages not in config
    orphans     Remove orphaned dependencies (autoremove)
    setup       Initial setup (detect package manager, install deps)

Options:
    -n, --dry-run         Show what would happen without making changes
    -y, --yes            Skip confirmation prompts
    -b, --backend        Specify package manager (apt, pacman, zypper, dnf, apk, flatpak, npm, yarn, bun, pip, pipx, poetry, cargo, gem, composer, go, brew, snap, github)
    -c, --config         Config file path (default: config.toml)
    -g, --groups-dir     Groups directory (default: groups/)
    -r, --remove-bloatware   Remove bloatware listed in bloatware.txt
    -h, --help           Show this help

Examples:
    $(basename "$0") sync
    $(basename "$0") sync --dry-run
    $(basename "$0") clean --yes
    $(basename "$0") unmanaged
    $(basename "$0") orphans

Configuration:
    - config.toml    Main configuration file
    - groups/        Directory with package group files (*.txt)
    - appsToInstall.txt  Simple package list (backward compatible)
EOF
}

is_applicable=1
detect_pkg_manager() {
    if command -v apt &> /dev/null; then
        echo "apt"
    elif command -v dnf &> /dev/null; then
        echo "dnf"
    elif command -v yum &> /dev/null; then
        echo "yum"
    elif command -v pacman &> /dev/null; then
        echo "pacman"
    elif command -v zypper &> /dev/null; then
        echo "zypper"
    elif command -v apk &> /dev/null; then
        echo "apk"
    else
        echo ""
    fi
}

install_deps() {
    pkg_manager=$(detect_pkg_manager)
    
    if [ -z "$pkg_manager" ]; then
        echo "Could not identify package manager"
        is_applicable=0
        return
    fi
    
    if ! command -v python3 &> /dev/null; then
        if [ "$pkg_manager" = "pacman" ]; then
            sudo pacman -Syu python
        elif [ "$pkg_manager" = "zypper" ]; then
            sudo zypper install python3
        elif [ "$pkg_manager" = "apt" ]; then
            sudo apt update && sudo apt install python3
        elif [ "$pkg_manager" = "dnf" ]; then
            sudo dnf install python3
        elif [ "$pkg_manager" = "apk" ]; then
            sudo apk add python3
        fi
    fi
    
    if [ ! -f "config.toml" ]; then
        echo "Warning: config.toml not found. Using defaults."
    fi
    
    if [ ! -d "groups" ]; then
        echo "Warning: groups/ directory not found. Using appsToInstall.txt"
    fi
}

COMMAND="${1:-sync}"
shift 2>/dev/null || true

case "$COMMAND" in
    -h|--help)
        show_help
        exit 0
        ;;
    setup)
        install_deps
        chmod +x declareApps.py
        ;;
    sync|clean|unmanaged|orphans)
        install_deps
        chmod +x declareApps.py
        python3 declareApps.py "$COMMAND" "$@"
        ;;
    *)
        python3 declareApps.py "$COMMAND" "$@"
        ;;
esac
