#!/usr/bin/env python3
import subprocess
import sys
import os
import argparse
import socket
import shlex
import shutil
import re
from pathlib import Path
import urllib.parse

VERSION = "1.0"

if sys.version_info >= (3, 11):
    import tomllib
else:
    try:
        import tomli as tomllib
    except ImportError:
        tomllib = None

KNOWN_BACKENDS = ["apt", "pacman", "zypper", "dnf", "apk", "flatpak", "npm", "yarn", "bun", "pip", "pipx", "poetry", "cargo", "gem", "composer", "go", "brew", "snap", "github"]

ALLOWED_INSTALL_PATHS = [
    os.path.normpath(os.path.abspath(os.path.expanduser(p)))
    for p in ("/usr/local/bin", "/opt/bin", "/opt/applications", "~/.local/bin")
]

if not ALLOWED_INSTALL_PATHS:
    print("ERROR: No valid install paths configured!")
    sys.exit(1)

class Config:
    def __init__(self):
        self.dry_run = False
        self.yes = False
        self.groups_dir = Path("groups")
        self.config_file = Path("config.toml")
        self.pkg_manager = "apt"
        self.hostname = socket.gethostname()
        self.enabled_backends = KNOWN_BACKENDS.copy()
        self.hooks = {"before_install": {}, "after_install": {}}
        self.hostname_packages = {}
        self.bloatware_file = Path("bloatware.txt")
        self.remove_bloatware = False
        self._cached_packages = None
        self._cached_github_packages = None
    
    def invalidate_cache(self):
        self._cached_packages = None
        self._cached_github_packages = None
    
    def get_all_packages(self):
        if self._cached_packages is None:
            self._cached_packages = _load_all_packages()
        return self._cached_packages
    
    def get_github_packages(self):
        if self._cached_github_packages is None:
            self._cached_github_packages = _load_github_packages()
        return self._cached_github_packages

    def load_config(self):
        if self.config_file.exists():
            if not tomllib:
                print(f"Warning: config.toml found but tomllib is not installed.")
                print("Install 'tomli' package or use Python 3.11+ for TOML support.")
                return
            try:
                with open(self.config_file, "rb") as f:
                    config = tomllib.load(f)
            except Exception as e:
                print(f"Error parsing config.toml: {e}")
                return
            
            enabled = config.get("enabled_backends")
            if enabled is not None and isinstance(enabled, list):
                validated = [b for b in enabled if b in KNOWN_BACKENDS]
                invalid = [b for b in enabled if b not in KNOWN_BACKENDS]
                if invalid:
                    print(f"Warning: Unknown backends in config: {invalid}")
                if validated:
                    self.enabled_backends = validated
                else:
                    print("Warning: No valid backends in config, using defaults")
            
            hostname = self.hostname
            for group_name, group_data in config.get("hostname_groups", {}).items():
                if isinstance(group_data, list):
                    if group_name == hostname:
                        if hostname not in self.hostname_packages:
                            self.hostname_packages[hostname] = []
                        for pkg in group_data:
                            if pkg not in self.hostname_packages[hostname]:
                                self.hostname_packages[hostname].append(pkg)
                elif isinstance(group_data, dict):
                    packages = group_data.get(hostname, [])
                    if packages:
                        if hostname not in self.hostname_packages:
                            self.hostname_packages[hostname] = []
                        for pkg in packages:
                            if pkg not in self.hostname_packages[hostname]:
                                self.hostname_packages[hostname].append(pkg)
            
            for group_name, group_data in config.get("groups", {}).items():
                if isinstance(group_data, dict):
                    self.hooks["before_install"].update(group_data.get("before_install", {}))
                    self.hooks["after_install"].update(group_data.get("after_install", {}))

config = Config()

def is_root():
    if sys.platform == "win32":
        return False
    return os.geteuid() == 0

def get_sudo():
    return ["sudo"] if not is_root() else []

_command_cache = {}

def check_command(cmd):
    if cmd in _command_cache:
        return _command_cache[cmd]
    available = shutil.which(cmd) is not None
    if not available:
        print(f"Error: Required command '{cmd}' not found. Please install it.")
    _command_cache[cmd] = available
    return available

def atomic_write(filepath, content):
    filepath = Path(filepath)
    tmp = filepath.with_suffix(filepath.suffix + '.tmp')
    try:
        with open(tmp, 'w', encoding='utf-8') as f:
            f.write(content)
        tmp.replace(filepath)
    except OSError as e:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass
        raise RuntimeError(f"Failed to write to {filepath}: {e}") from e
    except Exception as e:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass
        raise RuntimeError(f"Unexpected error writing to {filepath}: {e}") from e

def get_packages_from_file(filepath):
    apps = []
    with open(filepath, 'r', encoding='utf-8') as file:
        for line in file:
            stripped_line = line.strip()
            if not stripped_line or stripped_line.startswith('#'):
                continue
            if stripped_line.startswith('[') and stripped_line.endswith(']'):
                continue
            apps.append(stripped_line)
    return apps

def _load_all_packages():
    packages = {"apt": [], "pacman": [], "zypper": [], "dnf": [], "apk": [], "flatpak": [], "npm": [], "yarn": [], "bun": [], "pip": [], "pipx": [], "poetry": [], "cargo": [], "gem": [], "composer": [], "go": [], "brew": [], "snap": [], "github": []}
    
    if config.groups_dir.exists():
        for group_file in config.groups_dir.glob("*.txt"):
            group_name = group_file.stem
            
            with open(group_file, 'r', encoding='utf-8') as f:
                current_backend = None
                for line in f:
                    line = line.strip()
                    if not line or line.startswith('#'):
                        continue
                    
                    if line.startswith('[') and line.endswith(']'):
                        current_backend = line[1:-1]
                        if current_backend not in packages:
                            print(f"Warning: Unknown backend '{current_backend}' in {group_file.name}, skipping")
                            current_backend = None
                        continue
                    
                    if current_backend and current_backend in packages:
                        if current_backend == "github":
                            if '=' in line:
                                name = line.split('=')[0].strip()
                                packages[current_backend].append(name)
                        else:
                            packages[current_backend].append(line)
    
    apps_to_install = Path("appsToInstall.txt")
    if apps_to_install.exists():
        packages[config.pkg_manager].extend(get_packages_from_file(apps_to_install))
    
    hostname = config.hostname
    if hostname in config.hostname_packages:
        extra_packages = config.hostname_packages[hostname]
        for pkg in extra_packages:
            if pkg not in packages[config.pkg_manager]:
                packages[config.pkg_manager].append(pkg)
    
    return packages

def get_installed_packages(backend):
    try:
        if backend == "apt":
            result = subprocess.run(["apt", "list", "--installed"], capture_output=True, text=True)
            return [line.split("/")[0] for line in result.stdout.splitlines()[1:] if line and "/" in line]
        elif backend == "pacman":
            result = subprocess.run(["pacman", "-Qq"], capture_output=True, text=True)
            return result.stdout.splitlines()
        elif backend == "zypper":
            result = subprocess.run(["zypper", "packages", "--installed-only", "-i"], capture_output=True, text=True)
            packages = []
            for line in result.stdout.splitlines()[4:]:
                if line and "|" in line:
                    parts = line.split("|")
                    if len(parts) >= 3:
                        packages.append(parts[2].strip())
            return packages
        elif backend == "dnf":
            result = subprocess.run(["dnf", "list", "--installed"], capture_output=True, text=True)
            packages = []
            for line in result.stdout.splitlines()[1:]:
                parts = line.split()
                if not parts or parts[0] == "Installed":
                    continue
                name = parts[0]
                if '.' in name:
                    name = name.rsplit('.', 1)[0]
                packages.append(name)
            return packages
        elif backend == "apk":
            result = subprocess.run(["apk", "list", "--installed"], capture_output=True, text=True)
            packages = []
            for line in result.stdout.splitlines():
                if not line:
                    continue
                parts = line.split()
                if not parts:
                    continue
                name = parts[0]
                match = re.match(r'^(.+?)-\d', name)
                if match:
                    packages.append(match.group(1))
                elif name:
                    packages.append(name)
            return packages
        elif backend == "flatpak":
            result = subprocess.run(["flatpak", "list", "--app", "--columns=application"], capture_output=True, text=True)
            return [line.strip() for line in result.stdout.splitlines() if line]
        elif backend == "npm":
            result = subprocess.run(["npm", "list", "-g", "--depth=0", "--json"], capture_output=True, text=True, stderr=subprocess.DEVNULL)
            if result.returncode != 0:
                return []
            import json
            stdout = result.stdout
            json_start = stdout.find('{')
            if json_start != -1:
                try:
                    data = json.loads(stdout[json_start:])
                    return list(data.get("dependencies", {}).keys())
                except (ValueError, KeyError):
                    pass
            return [line.split("@")[0].strip() for line in stdout.splitlines() if line and "@" in line]
        elif backend == "yarn":
            result = subprocess.run(["yarn", "global", "list"], capture_output=True, text=True)
            if result.returncode != 0:
                return []
            packages = []
            for line in result.stdout.splitlines()[2:]:
                if line and "@" in line:
                    packages.append(line.split("@")[0].strip())
            return packages
        elif backend == "bun":
            result = subprocess.run(["bun", "pm", "-g", "ls"], capture_output=True, text=True)
            packages = []
            for line in result.stdout.splitlines()[1:]:
                if not line or "@" not in line:
                    continue
                name = line.split("@")[0].strip()
                if name and not name.startswith(" "):
                    packages.append(name)
            return packages
        elif backend == "cargo":
            result = subprocess.run(["cargo", "install", "--list"], capture_output=True, text=True)
            return [line.split(" v")[0] for line in result.stdout.splitlines() if line and not line.startswith(" ")]
        elif backend == "pip":
            result = subprocess.run(["pip", "list", "--format=json"], capture_output=True, text=True)
            if result.returncode == 0:
                try:
                    import json
                    data = json.loads(result.stdout)
                    return [pkg["name"] for pkg in data]
                except (ValueError, KeyError, TypeError):
                    pass
            result = subprocess.run(["pip", "list", "--format=freeze"], capture_output=True, text=True)
            packages = []
            for line in result.stdout.splitlines():
                if not line:
                    continue
                if "==" in line:
                    packages.append(line.split("==")[0])
                elif line.startswith("-e "):
                    parts = line.split()
                    if len(parts) >= 2:
                        pkg = parts[1]
                        if "#egg=" in pkg:
                            pkg = pkg.split("#egg=")[1]
                            if "&" in pkg:
                                pkg = pkg.split("&")[0]
                        elif pkg == ".":
                            continue
                        packages.append(pkg)
            return packages
        elif backend == "pipx":
            result = subprocess.run(["pipx", "list"], capture_output=True, text=True)
            return [line.split()[0] for line in result.stdout.splitlines()[2:] if line and line.split() and not line.startswith(" ")]
        elif backend == "poetry":
            result = subprocess.run(["poetry", "global", "list"], capture_output=True, text=True)
            return [line.split()[0] for line in result.stdout.splitlines() if line and line.split() and not line.startswith(" ")]
        elif backend == "gem":
            result = subprocess.run(["gem", "list", "--local"], capture_output=True, text=True)
            return [line.split()[0] for line in result.stdout.splitlines() if line and line.split() and not line.startswith(" ")]
        elif backend == "composer":
            result = subprocess.run(["composer", "global", "show", "--name-only"], capture_output=True, text=True)
            return [line.strip() for line in result.stdout.splitlines() if line and not line.startswith(" ")]
        elif backend == "go":
            go_bin = os.path.join(os.path.expanduser("~"), "go", "bin")
            if "GOPATH" in os.environ:
                go_bin = os.path.join(os.environ["GOPATH"], "bin")
            
            if not os.path.exists(go_bin):
                return []
            
            packages = []
            for f in os.listdir(go_bin):
                full_path = os.path.join(go_bin, f)
                if os.path.isfile(full_path) and os.access(full_path, os.X_OK):
                    packages.append(f)
            return packages
        elif backend == "brew":
            result = subprocess.run(["brew", "list"], capture_output=True, text=True)
            return [line.strip() for line in result.stdout.splitlines() if line]
        elif backend == "snap":
            result = subprocess.run(["snap", "list"], capture_output=True, text=True)
            return [line.split()[0] for line in result.stdout.splitlines()[1:] if line and line.split()]
        elif backend == "github":
            github_installed = Path("githubInstalled.txt")
            if github_installed.exists():
                packages = []
                with open(github_installed, 'r', encoding='utf-8') as f:
                    for line in f:
                        line = line.strip()
                        if '=' in line:
                            packages.append(line.split('=', 1)[0])
                        elif line:
                            packages.append(line)
                return packages
            return []
        return []
    except FileNotFoundError as e:
        print(f"Warning: {backend} not found, skipping")
        return []
    except Exception as e:
        print(f"Error getting {backend} packages: {e}")
        return []

def get_unmanaged_packages(backend):
    config_packages = config.get_all_packages()
    config_list = config_packages.get(backend, [])
    config_set = set(config_list)
    
    installed = set(get_installed_packages(backend))
    return list(installed - config_set)

def run_hook(hook_name, package):
    hooks = config.hooks.get(hook_name, {})
    if package in hooks:
        hook_cmd = hooks[package]
        dangerous_patterns = [
            r"\brm\s+-rf\s+[/~$]", r"\brm\s+-rf\s+\*",
            r"\bdd\s+if=", r">\s*/dev/sd", r"\bmkfs\.",
            r":\(\)\{:\|:&\}:", r">\s*/dev/sda", r">\s*/dev/nvme",
            r"\bchmod\s+-R\s+777\s+/", r">\s*/etc/passwd", r">\s*/etc/shadow",
            r"\bwget\b.*\|\s*\bsh\b", r"\bcurl\b.*\|\s*\bsh\b",
            r"\bchown\s+-R", r"\bchmod\s+-R\s+000",
            r"\brm\s+-rf", r"\brmdir\b", r"\bdel\s+[/sq]",
            r"\bformat\s+", r"\bfdisk\s+-", r"\bparted\s+",
            r"\bshutdown\b", r"\breboot\b", r"\binit\s+0", r"\binit\s+6",
            r"\|\s*\bsh\b", r"\$\(", r"`[^`]+`"
        ]
        hook_cmd_lower = hook_cmd.lower()
        for pattern in dangerous_patterns:
            if re.search(pattern, hook_cmd_lower):
                print(f"ERROR: Dangerous hook command detected for {package}: {hook_cmd}")
                return
        if hook_cmd.strip().startswith("sudo "):
            print(f"ERROR: Hooks cannot use sudo for {package}: {hook_cmd}")
            return
        if config.dry_run:
            print(f"[DRY RUN] Would run {hook_name} hook for {package}: {hook_cmd}")
            return
        print(f"WARNING: Running {hook_name} hook for {package}: {hook_cmd}")
        if not config.yes:
            response = input(f"Execute hook for {package}? [y/N]: ")
            if response.lower() != 'y':
                print("Hook skipped.")
                return
        subprocess.run(shlex.split(hook_cmd), check=False)

import urllib.request
import json
import urllib.error

def fetch_latest_release(repo_url, asset_type):
    match = re.match(r'https?://github\.com/([^/]+)/([^/]+?)(?:\.git)?/?$', repo_url)
    if not match:
        return None
    
    owner, repo = match.groups()
    api_url = f"https://api.github.com/repos/{owner}/{repo}/releases/latest"
    
    try:
        req = urllib.request.Request(api_url, headers={"User-Agent": f"LiNix/1.0 (Python {sys.version_info.major}.{sys.version_info.minor})"})
        with urllib.request.urlopen(req, timeout=10) as response:
            data = json.loads(response.read().decode())
        
        assets = data.get("assets", [])
        
        type_mapping = {
            "deb": [".deb", "amd64.deb", "x86_64.deb"],
            "rpm": [".rpm", "x86_64.rpm", "amd64.rpm"],
            "appimage": [".AppImage", ".appimage"],
            "snap": [".snap"],
            "tarball": [".tar.gz", ".tgz", ".tar"],
            "zip": [".zip"]
        }
        
        search_patterns = type_mapping.get(asset_type, [asset_type])
        
        for asset in assets:
            name = asset["name"].lower()
            for pattern in search_patterns:
                if pattern.lower() in name:
                    return asset["browser_download_url"]
        
        print(f"No {asset_type} asset found for {owner}/{repo}, skipping")
        return None
        
    except urllib.error.HTTPError as e:
        if e.code == 404:
            print(f"No release found for {owner}/{repo}, skipping")
        elif e.code == 403 or e.code == 429:
            print(f"Rate limited or forbidden for {owner}/{repo}. Try again later or add a GitHub token.")
        else:
            print(f"HTTP error {e.code} for {owner}/{repo}, skipping")
        return None
    except urllib.error.URLError as e:
        print(f"Network error for {owner}/{repo}: {e.reason}")
        return None
    except Exception as e:
        print(f"Error fetching release for {owner}/{repo}: {e}")
        return None

def parse_github_url(config_str):
    import json
    
    if not config_str:
        return {"url": None, "type": None, "path": "/usr/local/bin", "auto_latest": False}
    
    url_match = re.match(r'(https?://[^\s]+)', config_str)
    if not url_match:
        url = config_str.strip()
        return {"url": url, "type": None, "path": "/usr/local/bin", "auto_latest": False}
    
    url = url_match.group(1)
    remaining = config_str[len(url):].strip()
    
    result = {"url": url, "type": None, "path": "/usr/local/bin", "auto_latest": False}
    
    if remaining.startswith('{'):
        try:
            config_obj = json.loads(remaining)
            result["type"] = config_obj.get("type")
            result["path"] = config_obj.get("path", "/usr/local/bin")
        except json.JSONDecodeError:
            pass
    
    # Check if this is an auto-latest URL (just base repo, no release/tag)
    if "/releases/" not in url and "/tag/" not in url and not url.endswith(('.tar.gz', '.tgz', '.deb', '.rpm', '.AppImage', '.snap', '.zip')):
        result["auto_latest"] = True
        return result
    
    if not result["type"]:
        if ".deb" in url:
            result["type"] = "deb"
        elif ".rpm" in url:
            result["type"] = "rpm"
        elif ".AppImage" in url:
            result["type"] = "appimage"
        elif ".snap" in url:
            result["type"] = "snap"
        elif ".tar.gz" in url or ".tgz" in url or url.endswith(".tar"):
            result["type"] = "tarball"
        elif ".zip" in url:
            result["type"] = "zip"
    
    return result

def _load_github_packages():
    packages = {}
    if config.groups_dir.exists():
        for group_file in config.groups_dir.glob("*.txt"):
            with open(group_file, 'r', encoding='utf-8') as f:
                current_backend = None
                for line in f:
                    line = line.strip()
                    if not line or line.startswith('#'):
                        continue
                    
                    if line.startswith('[') and line.endswith(']'):
                        current_backend = line[1:-1]
                        continue
                    
                    if current_backend == "github":
                        if '=' in line:
                            name, url_config = line.split('=', 1)
                            name = name.strip()
                            packages[name.strip()] = parse_github_url(url_config.strip())
                        else:
                            pass
    return packages

def is_path_safe(path, create_if_missing=False):
    abs_path = os.path.normpath(os.path.abspath(os.path.expanduser(path)))
    if not any(abs_path == a or abs_path.startswith(a + os.sep) for a in ALLOWED_INSTALL_PATHS):
        return False
    check = Path(abs_path)
    while not check.exists():
        check = check.parent
    if not os.access(check, os.W_OK):
        return False
    if create_if_missing and not os.path.exists(abs_path):
        try:
            os.makedirs(abs_path, exist_ok=True)
        except OSError:
            return False
    return True

def is_path_safe_for_extraction(abs_file_path, abs_extract_dir):
    try:
        common = os.path.commonpath([abs_file_path, abs_extract_dir])
        return common == abs_extract_dir
    except ValueError:
        return False

def safe_extract_copy(extract_dir, install_path, package_lower):
    return safe_extract_copy_return_list(extract_dir, install_path, package_lower)

def safe_extract_copy_return_list(extract_dir, install_path, package_lower):
    installed_files = []
    abs_extract_dir = os.path.abspath(extract_dir)
    for root, dirs, files in os.walk(extract_dir, followlinks=False):
        dirs[:] = [d for d in dirs if os.path.islink(os.path.join(root, d)) is False]
        for f in files:
            file_path = os.path.join(root, f)
            if os.path.islink(file_path):
                continue
            abs_file_path = os.path.abspath(file_path)
            if not is_path_safe_for_extraction(abs_file_path, abs_extract_dir):
                print(f"Warning: Skipping file outside extraction directory: {file_path}")
                continue
            if not os.path.isfile(file_path):
                continue
            should_copy = False
            if os.access(file_path, os.X_OK) or f.endswith(".sh"):
                if f.lower().startswith(package_lower) or f.lower() == package_lower:
                    should_copy = True
                elif "/bin/" in file_path or "/sbin/" in file_path:
                    should_copy = True
            if should_copy:
                dst = os.path.join(install_path, f)
                shutil.copy2(file_path, dst)
                os.chmod(dst, 0o755)
                installed_files.append(dst)
    return installed_files

def install_github_package(package):
    github_packages = config.get_github_packages()
    if package not in github_packages:
        print(f"Package {package} not found in github config, skipping")
        return False
    
    pkg_info = github_packages[package]
    url = pkg_info["url"]
    pkg_type = pkg_info["type"]
    install_path = os.path.expanduser(pkg_info["path"])
    
    if not is_path_safe(install_path, create_if_missing=True):
        print(f"Error: Install path '{install_path}' is not in allowed paths: {ALLOWED_INSTALL_PATHS}")
        return False
    
    if not check_command("curl"):
        return False
    
    if pkg_type in ["tarball", "zip"] and not check_command("tar" if pkg_type == "tarball" else "unzip"):
        return False
    
    auto_latest = pkg_info.get("auto_latest", False)
    
    if auto_latest:
        if not pkg_type:
            print(f"Asset type required for auto-latest: {package}, skipping")
            return False
        print(f"Fetching latest release for {url} (type: {pkg_type})")
        latest_url = fetch_latest_release(url, pkg_type)
        if not latest_url:
            return False
        url = latest_url
        print(f"Found latest release: {url}")
    
    print(f"Installing {package} from {url} (type: {pkg_type or 'auto-detect'})")
    
    import tempfile
    import shutil
    
    installed_files = []
    
    with tempfile.TemporaryDirectory() as tmpdir:
        parsed = urllib.parse.urlparse(url)
        filename = os.path.basename(parsed.path) if parsed.path else "download"
        if not filename or filename == '/':
            filename = "download"
        filepath = os.path.join(tmpdir, filename)
        
        result = subprocess.run(["curl", "-L", "-o", filepath, "--max-time", "300", url], capture_output=True, text=True)
        if result.returncode != 0:
            print(f"Failed to download {url}: {result.stderr}")
            return False
        
        if not os.path.exists(filepath) or os.path.getsize(filepath) == 0:
            print(f"Downloaded file is empty or missing: {filepath}")
            return False
        
        try:
            if pkg_type == "deb":
                result = subprocess.run(get_sudo() + ["dpkg", "-i", filepath])
                if result.returncode != 0:
                    print(f"Failed to install deb package")
                    return False
            elif pkg_type == "rpm":
                result = subprocess.run(get_sudo() + ["rpm", "-i", filepath])
                if result.returncode != 0:
                    print(f"Failed to install rpm package")
                    return False
            elif pkg_type == "appimage":
                os.makedirs(install_path, exist_ok=True)
                result = subprocess.run(["chmod", "+x", filepath])
                if result.returncode != 0:
                    print(f"Failed to make executable: {filepath}")
                    return False
                dest = os.path.join(install_path, filename)
                shutil.copy(filepath, dest)
                installed_files.append(dest)
            elif pkg_type == "snap":
                result = subprocess.run(["snap", "install", "--dangerous", filepath])
                if result.returncode != 0:
                    print(f"Failed to install snap package: {result.stderr}")
                    return False
            elif pkg_type == "tarball":
                extract_dir = os.path.join(tmpdir, "extract")
                os.makedirs(extract_dir, exist_ok=True)
                result = subprocess.run(["tar", "-xf", filepath, "-C", extract_dir], capture_output=True)
                if result.returncode != 0:
                    print(f"Failed to extract tarball: {result.stderr.decode()}")
                    return False
                os.makedirs(install_path, exist_ok=True)
                installed_files.extend(safe_extract_copy_return_list(extract_dir, install_path, package.lower()))
            elif pkg_type == "zip":
                extract_dir = os.path.join(tmpdir, "extract")
                os.makedirs(extract_dir, exist_ok=True)
                result = subprocess.run(["unzip", "-o", filepath, "-d", extract_dir], capture_output=True, text=True)
                if result.returncode != 0:
                    print(f"Failed to extract zip: {result.stderr}")
                    return False
                os.makedirs(install_path, exist_ok=True)
                installed_files.extend(safe_extract_copy_return_list(extract_dir, install_path, package.lower()))
        except Exception as e:
            print(f"Installation failed: {e}")
            for f in installed_files:
                try:
                    if os.path.isfile(f):
                        os.remove(f)
                        print(f"Cleaned up: {f}")
                except OSError:
                    pass
            raise
    
    github_installed = Path("githubInstalled.txt")
    installed_map = {}
    if github_installed.exists():
        with open(github_installed, 'r', encoding='utf-8') as f:
            for line in f:
                line = line.strip()
                if '=' in line:
                    k, v = line.split('=', 1)
                    installed_map[k] = v
                elif line:
                    installed_map[line] = line
    
    if installed_files:
        installed_map[package] = ",".join(installed_files)
    elif pkg_type in ["deb", "rpm", "snap"]:
        installed_map[package] = f"[{pkg_type}]"
    else:
        installed_map[package] = filename
    
    if installed_map:
        content = "\n".join(f"{k}={v}" for k, v in installed_map.items()) + "\n"
    else:
        github_installed.unlink(missing_ok=True)
        print(f"{package} installed successfully")
        return True
    
    atomic_write(github_installed, content)
    config.invalidate_cache()
    
    print(f"{package} installed successfully")
    return True

def remove_github_package(package):
    github_installed = Path("githubInstalled.txt")
    if not github_installed.exists():
        print(f"{package}: not installed via github, skipping")
        return False
    
    installed_map = {}
    with open(github_installed, 'r', encoding='utf-8') as f:
        for line in f:
            line = line.strip()
            if '=' in line:
                k, v = line.split('=', 1)
                installed_map[k] = v
            elif line:
                installed_map[line] = line
    
    if package not in installed_map:
        print(f"{package}: not installed via github, skipping")
        return False
    
    github_packages = config.get_github_packages()
    if package in github_packages:
        pkg_info = github_packages[package]
        install_path = os.path.expanduser(pkg_info["path"])
        
        files_to_remove = installed_map[package].split(",")
        for filename in files_to_remove:
            if os.path.isabs(filename):
                exact_path = filename
            else:
                exact_path = os.path.join(install_path, filename)
            if os.path.isfile(exact_path):
                os.remove(exact_path)
                print(f"Removed {exact_path}")
            else:
                print(f"Warning: File not found at {exact_path}, cannot remove")
    
    del installed_map[package]
    if installed_map:
        content = "\n".join(f"{k}={v}" for k, v in installed_map.items()) + "\n"
        atomic_write(github_installed, content)
    else:
        if github_installed.exists():
            github_installed.unlink()
    
    config.invalidate_cache()
    
    print(f"{package}: removed")
    return True

BACKEND_COMMANDS = {
    "apt": "apt", "pacman": "pacman", "zypper": "zypper", "dnf": "dnf", "apk": "apk",
    "flatpak": "flatpak", "npm": "npm", "yarn": "yarn", "bun": "bun",
    "cargo": "cargo", "pip": "pip", "pipx": "pipx", "poetry": "poetry",
    "gem": "gem", "composer": "composer", "go": "go", "brew": "brew", "snap": "snap",
    "github": "curl"
}

def install_package(backend, package):
    if backend in BACKEND_COMMANDS and not check_command(BACKEND_COMMANDS[backend]):
        return False
    
    run_hook("before_install", package)
    
    success = False
    
    if config.dry_run:
        print(f"[DRY RUN] Would install: {backend} {package}")
        success = True
    else:
        if backend == "apt":
            result = subprocess.run(get_sudo() + ["apt", "install", "-y", package])
            success = result.returncode == 0
        elif backend == "pacman":
            result = subprocess.run(get_sudo() + ["pacman", "-S", "--noconfirm", package])
            success = result.returncode == 0
        elif backend == "zypper":
            result = subprocess.run(get_sudo() + ["zypper", "install", "-y", package])
            success = result.returncode == 0
        elif backend == "dnf":
            result = subprocess.run(get_sudo() + ["dnf", "install", "-y", package])
            success = result.returncode == 0
        elif backend == "apk":
            result = subprocess.run(get_sudo() + ["apk", "add", package])
            success = result.returncode == 0
        elif backend == "flatpak":
            result = subprocess.run(get_sudo() + ["flatpak", "install", "-y", package])
            success = result.returncode == 0
        elif backend == "npm":
            result = subprocess.run(["npm", "install", "-g", package])
            success = result.returncode == 0
        elif backend == "yarn":
            result = subprocess.run(["yarn", "global", "add", package])
            success = result.returncode == 0
        elif backend == "bun":
            result = subprocess.run(["bun", "add", "-g", package])
            success = result.returncode == 0
        elif backend == "cargo":
            result = subprocess.run(["cargo", "install", package])
            success = result.returncode == 0
        elif backend == "pip":
            if is_root():
                result = subprocess.run(["pip", "install", package])
            else:
                result = subprocess.run(["pip", "install", "--user", package])
            success = result.returncode == 0
        elif backend == "pipx":
            result = subprocess.run(["pipx", "install", package])
            success = result.returncode == 0
        elif backend == "poetry":
            result = subprocess.run(["poetry", "self", "add", package])
            success = result.returncode == 0
        elif backend == "gem":
            result = subprocess.run(["gem", "install", package])
            success = result.returncode == 0
        elif backend == "composer":
            result = subprocess.run(["composer", "global", "require", package])
            success = result.returncode == 0
        elif backend == "go":
            result = subprocess.run(["go", "install", package + "@latest"])
            success = result.returncode == 0
        elif backend == "brew":
            result = subprocess.run(["brew", "install", package])
            success = result.returncode == 0
        elif backend == "snap":
            result = subprocess.run(["snap", "install", package], capture_output=True, text=True)
            if result.returncode != 0:
                stderr_lower = result.stderr.lower()
                if "requires classic confinement" in stderr_lower or "use --classic" in stderr_lower:
                    result = subprocess.run(["snap", "install", "--classic", package])
                    success = result.returncode == 0
                else:
                    print(f"Failed to install snap {package}: {result.stderr}")
                    success = False
            else:
                success = True
        elif backend == "github":
            success = install_github_package(package)
    
    if success:
        run_hook("after_install", package)
    else:
        print(f"Warning: {backend} install of {package} failed, skipping after_install hook")
    
    return success

def remove_package(backend, package):
    if backend in BACKEND_COMMANDS and not check_command(BACKEND_COMMANDS[backend]):
        return False
    
    success = False
    
    if config.dry_run:
        print(f"[DRY RUN] Would remove: {backend} {package}")
        success = True
    else:
        if backend == "apt":
            result = subprocess.run(get_sudo() + ["apt", "remove", "-y", package])
            success = result.returncode == 0
        elif backend == "pacman":
            result = subprocess.run(get_sudo() + ["pacman", "-R", "--noconfirm", package])
            success = result.returncode == 0
        elif backend == "zypper":
            result = subprocess.run(get_sudo() + ["zypper", "remove", "-y", package])
            success = result.returncode == 0
        elif backend == "dnf":
            result = subprocess.run(get_sudo() + ["dnf", "remove", "-y", package])
            success = result.returncode == 0
        elif backend == "apk":
            result = subprocess.run(get_sudo() + ["apk", "del", package])
            success = result.returncode == 0
        elif backend == "flatpak":
            result = subprocess.run(["flatpak", "remove", "-y", package])
            success = result.returncode == 0
        elif backend == "npm":
            result = subprocess.run(["npm", "uninstall", "-g", package])
            success = result.returncode == 0
        elif backend == "yarn":
            result = subprocess.run(["yarn", "global", "remove", package])
            success = result.returncode == 0
        elif backend == "bun":
            result = subprocess.run(["bun", "remove", "-g", package])
            success = result.returncode == 0
        elif backend == "cargo":
            result = subprocess.run(["cargo", "uninstall", package])
            success = result.returncode == 0
        elif backend == "pip":
            result = subprocess.run(["pip", "uninstall", "-y", package])
            success = result.returncode == 0
        elif backend == "pipx":
            result = subprocess.run(["pipx", "uninstall", package])
            success = result.returncode == 0
        elif backend == "poetry":
            result = subprocess.run(["poetry", "self", "remove", package])
            success = result.returncode == 0
        elif backend == "gem":
            result = subprocess.run(["gem", "uninstall", package])
            success = result.returncode == 0
        elif backend == "composer":
            result = subprocess.run(["composer", "global", "remove", package])
            success = result.returncode == 0
        elif backend == "go":
            go_bin = os.path.join(os.path.expanduser("~"), "go", "bin")
            if "GOPATH" in os.environ:
                go_bin = os.path.join(os.environ["GOPATH"], "bin")
            
            binary_names_to_try = [package.split('@')[0]]
            if "/" in package:
                parts = package.split("/")
                if len(parts) >= 2:
                    binary_name = parts[-1].split('@')[0]
                    binary_names_to_try.append(binary_name)
            
            removed = False
            for binary_name in binary_names_to_try:
                binary_path = os.path.join(go_bin, binary_name)
                if os.path.isfile(binary_path):
                    os.remove(binary_path)
                    print(f"Removed {binary_path}")
                    removed = True
                    break
            
            if not removed:
                print(f"Could not find binary for {package} in go/bin")
            success = removed
        elif backend == "brew":
            result = subprocess.run(["brew", "uninstall", package])
            success = result.returncode == 0
        elif backend == "snap":
            result = subprocess.run(["snap", "remove", package])
            success = result.returncode == 0
        elif backend == "github":
            success = remove_github_package(package)
    
    return success

def install_packages_batch(backend, packages):
    if not packages:
        return True
    
    if backend in BACKEND_COMMANDS and not check_command(BACKEND_COMMANDS[backend]):
        return False
    
    if config.dry_run:
        print(f"[DRY RUN] Would install via {backend}: {', '.join(packages)}")
        return True
    
    if backend == "apt":
        result = subprocess.run(get_sudo() + ["apt", "install", "-y"] + list(packages))
        return result.returncode == 0
    elif backend == "pacman":
        result = subprocess.run(get_sudo() + ["pacman", "-S", "--noconfirm"] + list(packages))
        return result.returncode == 0
    elif backend == "zypper":
        result = subprocess.run(get_sudo() + ["zypper", "install", "-y"] + list(packages))
        return result.returncode == 0
    elif backend == "dnf":
        result = subprocess.run(get_sudo() + ["dnf", "install", "-y"] + list(packages))
        return result.returncode == 0
    elif backend == "apk":
        result = subprocess.run(get_sudo() + ["apk", "add"] + list(packages))
        return result.returncode == 0
    elif backend == "flatpak":
        result = subprocess.run(get_sudo() + ["flatpak", "install", "-y"] + list(packages))
        return result.returncode == 0
    elif backend == "npm":
        result = subprocess.run(["npm", "install", "-g"] + list(packages))
        return result.returncode == 0
    elif backend == "yarn":
        result = subprocess.run(["yarn", "global", "add"] + list(packages))
        return result.returncode == 0
    elif backend == "bun":
        result = subprocess.run(["bun", "add", "-g"] + list(packages))
        return result.returncode == 0
    elif backend == "pip":
        if is_root():
            result = subprocess.run(["pip", "install"] + list(packages))
        else:
            result = subprocess.run(["pip", "install", "--user"] + list(packages))
        return result.returncode == 0
    elif backend == "gem":
        result = subprocess.run(["gem", "install"] + list(packages))
        return result.returncode == 0
    elif backend == "brew":
        result = subprocess.run(["brew", "install"] + list(packages))
        return result.returncode == 0
    elif backend == "snap":
        success = True
        for pkg in packages:
            result = subprocess.run(["snap", "install", pkg], capture_output=True, text=True)
            if result.returncode != 0:
                stderr_lower = result.stderr.lower()
                if "requires classic confinement" in stderr_lower or "use --classic" in stderr_lower:
                    result = subprocess.run(["snap", "install", "--classic", pkg])
                    if result.returncode != 0:
                        print(f"Failed to install snap {pkg}: {result.stderr}")
                        success = False
                else:
                    print(f"Failed to install snap {pkg}: {result.stderr}")
                    success = False
        return success
    elif backend == "github":
        success = True
        for pkg in packages:
            if not install_github_package(pkg):
                success = False
        return success
    
    return False

def remove_packages_batch(backend, packages):
    if not packages:
        return True
    
    if backend in BACKEND_COMMANDS and not check_command(BACKEND_COMMANDS[backend]):
        return False
    
    if config.dry_run:
        print(f"[DRY RUN] Would remove via {backend}: {', '.join(packages)}")
        return True
    
    if backend == "apt":
        result = subprocess.run(get_sudo() + ["apt", "remove", "-y"] + list(packages))
        return result.returncode == 0
    elif backend == "pacman":
        result = subprocess.run(get_sudo() + ["pacman", "-R", "--noconfirm"] + list(packages))
        return result.returncode == 0
    elif backend == "zypper":
        result = subprocess.run(get_sudo() + ["zypper", "remove", "-y"] + list(packages))
        return result.returncode == 0
    elif backend == "dnf":
        result = subprocess.run(get_sudo() + ["dnf", "remove", "-y"] + list(packages))
        return result.returncode == 0
    elif backend == "apk":
        result = subprocess.run(get_sudo() + ["apk", "del"] + list(packages))
        return result.returncode == 0
    elif backend == "flatpak":
        result = subprocess.run(["flatpak", "remove", "-y"] + list(packages))
        return result.returncode == 0
    elif backend == "npm":
        result = subprocess.run(["npm", "uninstall", "-g"] + list(packages))
        return result.returncode == 0
    elif backend == "yarn":
        result = subprocess.run(["yarn", "global", "remove"] + list(packages))
        return result.returncode == 0
    elif backend == "bun":
        result = subprocess.run(["bun", "remove", "-g"] + list(packages))
        return result.returncode == 0
    elif backend == "pip":
        result = subprocess.run(["pip", "uninstall", "-y"] + list(packages))
        return result.returncode == 0
    elif backend == "gem":
        result = subprocess.run(["gem", "uninstall"] + list(packages))
        return result.returncode == 0
    elif backend == "brew":
        result = subprocess.run(["brew", "uninstall"] + list(packages))
        return result.returncode == 0
    elif backend == "snap":
        result = subprocess.run(["snap", "remove"] + list(packages))
        return result.returncode == 0
    elif backend == "github":
        success = True
        for pkg in packages:
            if not remove_github_package(pkg):
                success = False
        return success
    
    return False

def sync_packages(backend):
    config_packages = config.get_all_packages()
    config_list = config_packages.get(backend, [])
    config_set = set(config_list)
    
    installed_packages = get_installed_packages(backend)
    installed_set = set(installed_packages)
    
    to_install = config_set - installed_set
    to_remove = installed_set - config_set
    
    if to_install:
        print(f"\n=== {backend}: Packages to install ===")
        for pkg in sorted(to_install):
            print(f"  + {pkg}")
    
    if to_remove:
        print(f"\n=== {backend}: Packages to remove ===")
        for pkg in sorted(to_remove):
            print(f"  - {pkg}")
    
    if not config.yes:
        if to_install or to_remove:
            response = input("\nProceed? [y/N]: ")
            if response.lower() != 'y':
                print("Aborted.")
                return
    
    if to_install:
        print(f"\n=== {backend}: Installing packages ===")
        if install_packages_batch(backend, to_install):
            print(f"Successfully installed {len(to_install)} packages")
        else:
            print(f"Some packages may have failed to install")
    
    if to_remove:
        print(f"\n=== {backend}: Removing packages ===")
        if remove_packages_batch(backend, to_remove):
            print(f"Successfully removed {len(to_remove)} packages")
        else:
            print(f"Some packages may have failed to remove")

def clean_packages(backend):
    unmanaged = get_unmanaged_packages(backend)
    
    if not unmanaged:
        print(f"No unmanaged packages for {backend}")
        return
    
    print(f"\n=== {backend}: Unmanaged packages (not in config) ===")
    for pkg in sorted(unmanaged):
        print(f"  - {pkg}")
    
    if not config.yes:
        response = input(f"\nRemove {len(unmanaged)} unmanaged packages? [y/N]: ")
        if response.lower() != 'y':
            print("Aborted.")
            return
    
    for pkg in unmanaged:
        remove_package(backend, pkg)

def list_unmanaged():
    for backend in config.enabled_backends:
        unmanaged = get_unmanaged_packages(backend)
        if unmanaged:
            print(f"\n=== {backend}: Unmanaged packages ===")
            for pkg in sorted(unmanaged):
                print(f"  {pkg}")

def clean_orphans(backend):
    if backend not in ["apt", "pacman", "zypper", "dnf", "apk"]:
        print(f"Orphan cleanup not supported for {backend}")
        return
    
    if config.dry_run:
        print(f"[DRY RUN] Would clean orphans for {backend}")
        return
    
    if backend == "apt":
        cmd = get_sudo() + ["apt", "autoremove", "--purge", "-y"]
        cmd_str = "apt autoremove --purge -y"
    elif backend == "pacman":
        orphans_result = subprocess.run(["pacman", "-Qdtq"], capture_output=True, text=True)
        if orphans_result.returncode != 0 or not orphans_result.stdout.strip():
            print("No orphaned packages found.")
            return
        orphan_pkgs = orphans_result.stdout.strip().splitlines()
        orphan_pkgs = [p for p in orphan_pkgs if p and re.match(r'^[a-zA-Z0-9][a-zA-Z0-9_.+\-:@]*$', p)]
        cmd = get_sudo() + ["pacman", "-Rns", "--noconfirm"] + orphan_pkgs
        cmd_str = f"pacman -Rns --noconfirm ({len(orphan_pkgs)} packages)"
    elif backend == "dnf":
        cmd = get_sudo() + ["dnf", "autoremove", "-y"]
        cmd_str = "dnf autoremove -y"
    elif backend == "apk":
        cmd = get_sudo() + ["apk", "cache", "-v", "clean"]
        cmd_str = "apk cache -v clean"
    elif backend == "zypper":
        orphans_result = subprocess.run(["zypper", "packages", "--orphaned"], capture_output=True, text=True)
        orphan_pkgs = []
        for line in orphans_result.stdout.splitlines():
            stripped = line.strip()
            if not stripped or stripped.startswith(("--", "S ", "Status")):
                continue
            if "|" not in line:
                continue
            parts = line.split("|")
            if len(parts) >= 3:
                pkg = parts[2].strip()
                if pkg and not pkg.startswith("-") and pkg != "Name" and re.match(r'^[a-zA-Z0-9][a-zA-Z0-9_.+\-:@]*$', pkg):
                    orphan_pkgs.append(pkg)
        if not orphan_pkgs:
            print("No orphaned packages found.")
            return
        cmd = get_sudo() + ["zypper", "remove", "-y"] + orphan_pkgs
        cmd_str = f"zypper remove -y ({len(orphan_pkgs)} packages)"
    else:
        print(f"Orphan cleanup not supported for {backend}")
        return
    
    print(f"\n=== {backend}: Orphan packages (unused dependencies) ===")
    if not config.yes:
        response = input(f"Run '{cmd_str}' to remove orphaned packages? [y/N]: ")
        if response.lower() != 'y':
            print("Aborted.")
            return
    
    subprocess.run(cmd)

def get_bloatware():
    bloatware = []
    if not config.bloatware_file.exists():
        return bloatware
    
    with open(config.bloatware_file, 'r', encoding='utf-8') as f:
        current_backend = None
        for line in f:
            line = line.strip()
            if not line or line.startswith('#'):
                continue
            
            if line.startswith('[') and line.endswith(']'):
                current_backend = line[1:-1]
                continue
            
            bloatware.append((line, current_backend))
    
    return bloatware

def uninstall_bloatware():
    bloatware = get_bloatware()
    
    if not bloatware:
        print("No bloatware to remove (bloatware.txt is empty or not found)")
        return
    
    print("\n=== Bloatware Removal ===")
    
    cached_installed = {}
    for backend in config.enabled_backends:
        cached_installed[backend] = get_installed_packages(backend)
    
    for package, specified_backend in bloatware:
        backend = specified_backend
        if backend is None:
            for b, installed in cached_installed.items():
                if package in installed:
                    backend = b
                    break
        
        if backend is None:
            print(f"  {package}: not found in any backend, skipping")
            continue
        
        if backend not in cached_installed:
            print(f"  {package}: backend {backend} not available, skipping")
            continue
            
        if package not in cached_installed[backend]:
            if specified_backend is not None:
                print(f"  {package}: not found in specified backend {backend}, skipping")
            else:
                print(f"  {package}: not found in any backend, skipping")
            continue
        
        if config.dry_run:
            print(f"  {package}: would be removed via {backend}")
            continue
        
        print(f"  {package}: removing via {backend}...")
        if remove_package(backend, package):
            print(f"  {package}: removed")
        else:
            print(f"  {package}: removal may have failed")

def main():
    parser = argparse.ArgumentParser(description="LiNix - Declarative Package Manager")
    parser.add_argument("command", nargs="?", default="sync", help="Command: sync, clean, unmanaged, orphans")
    parser.add_argument("--dry-run", "-n", action="store_true", help="Show what would happen without making changes")
    parser.add_argument("--yes", "-y", action="store_true", help="Skip confirmation prompts")
    parser.add_argument("--backend", "-b", help="Package manager backend (apt, pacman, zypper, dnf, apk, flatpak, npm, yarn, bun, pip, pipx, poetry, cargo, gem, composer, go, brew, snap, github)")
    parser.add_argument("--config", "-c", help="Config file path")
    parser.add_argument("--groups-dir", "-g", help="Groups directory")
    parser.add_argument("--remove-bloatware", "-r", action="store_true", help="Remove bloatware listed in bloatware.txt")
    
    args = parser.parse_args()
    
    config.dry_run = args.dry_run
    config.yes = args.yes
    config.remove_bloatware = args.remove_bloatware
    
    if args.backend:
        config.pkg_manager = args.backend
        config.enabled_backends = [args.backend]
    
    if args.config:
        config.config_file = Path(args.config)
    
    if args.groups_dir:
        config.groups_dir = Path(args.groups_dir)
    
    config.load_config()
    
    system_backends = {"apt", "pacman", "zypper", "dnf", "apk", "flatpak"}
    if not is_root() and any(b in config.enabled_backends for b in system_backends):
        print("Warning: System package managers require root privileges.")
        print("Commands will be run with sudo automatically.")
    
    if config.pkg_manager not in config.enabled_backends:
        config.enabled_backends.append(config.pkg_manager)
    
    if args.command == "sync":
        for backend in config.enabled_backends:
            sync_packages(backend)
        if config.remove_bloatware:
            uninstall_bloatware()
    elif args.command == "clean":
        for backend in config.enabled_backends:
            clean_packages(backend)
    elif args.command == "unmanaged":
        list_unmanaged()
    elif args.command == "orphans":
        for backend in config.enabled_backends:
            clean_orphans(backend)
    else:
        print(f"Unknown command: {args.command}")
        print("Available commands: sync, clean, unmanaged, orphans")
        sys.exit(1)

if __name__ == "__main__":
    main()
