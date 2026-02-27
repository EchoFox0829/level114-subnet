#!/usr/bin/env python3

"""
Level114 auto registration helper.

Usage:
    python auto_register.py <minecraft_hostname> <wallet_start> <wallet_end>

Example:
    python auto_register.py angel.minecraft.com 32 33

Behavior:
    - For each wallet number N in [start, end], construct:
        wallet name:  tm_sn114_ck_mainnet_N
        hotkey name:  tm_sn114_hk_mainnet_N
        port:         25000 + N  (25001 => wallet 1)
    - Invoke neurons/miner.py to register the server and save credentials to credentials/.
    - Read the saved JSON credentials and update minecraft-server/serverN/plugins/Level114/config.yml
        with url, serverId, serverApiKey.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path
import shutil

try:
    import yaml  # type: ignore
except Exception:
    yaml = None  # We'll write a minimal YAML fallback if PyYAML is not installed


PROJECT_ROOT = Path(__file__).resolve().parent


def compute_wallet_names(wallet_number: int) -> tuple[str, str]:
    wallet_name = f"tm_sn114_ck_mainnet_{wallet_number}"
    hotkey_name = f"tm_sn114_hk_mainnet_{wallet_number}"
    return wallet_name, hotkey_name


def compute_port(wallet_number: int) -> int:
    return 25000 + wallet_number


def run_registration(miner_py: Path, hostname: str, wallet_name: str, hotkey_name: str, port: int, action: str = "register") -> int:
    cmd = [
        sys.executable,
        str(miner_py),
        "--wallet.name",
        wallet_name,
        "--wallet.hotkey",
        hotkey_name,
        "--minecraft_hostname",
        hostname,
        "--minecraft_port",
        str(port),
        "--action",
        action,
        "--logging.debug",
    ]

    env = os.environ.copy()
    env["PYTHONPATH"] = f"{PROJECT_ROOT}:{env.get('PYTHONPATH','')}"

    completed = subprocess.run(cmd, cwd=str(PROJECT_ROOT), env=env)
    return completed.returncode


def find_credentials_json(credentials_dir: Path, wallet_name: str, hotkey_name: str, hostname: str) -> Path | None:
    # Matches pattern written by neurons/miner.py
    safe_hostname = "".join([c if c.isalnum() or c in ("_", "-") else "_" for c in hostname])
    expected = credentials_dir / f"minecraft_server_{wallet_name}_{hotkey_name}_{safe_hostname}.json"
    if expected.exists():
        return expected
    # Fallback: scan for closest match (in case of slight differences)
    prefix = f"minecraft_server_{wallet_name}_{hotkey_name}_"
    for p in credentials_dir.glob(prefix + "*.json"):
        return p
    return None


def load_credentials(json_path: Path) -> dict:
    with json_path.open("r", encoding="utf-8") as f:
        return json.load(f)


def ensure_yaml_loaded():
    global yaml
    if yaml is None:
        raise RuntimeError(
            "PyYAML is required to update plugin config.yml. Install with: pip install PyYAML"
        )


def update_plugin_config(server_number: int, collector_url: str, server_id: str, api_token: str) -> Path:
    ensure_yaml_loaded()
    config_path = (
        PROJECT_ROOT
        / "minecraft-server"
        / f"server{server_number}"
        / "plugins"
        / "Level114"
        / "config.yml"
    )
    config_path.parent.mkdir(parents=True, exist_ok=True)

    data = {}
    if config_path.exists():
        try:
            with config_path.open("r", encoding="utf-8") as f:
                data = yaml.safe_load(f) or {}
        except Exception:
            data = {}

    data["url"] = collector_url
    data["serverId"] = server_id
    data["serverApiKey"] = api_token
    if "sendReportPeriodTicks" not in data:
        data["sendReportPeriodTicks"] = 1200

    with config_path.open("w", encoding="utf-8") as f:
        yaml.safe_dump(data, f, sort_keys=False)

    return config_path


def ensure_server_properties(server_number: int, port: int) -> Path:
    """Ensure required properties are set in server.properties for a server."""
    server_dir = PROJECT_ROOT / "minecraft-server" / f"server{server_number}"
    props_path = server_dir / "server.properties"
    desired = {
        "enable-query": "true",
        "enable-status": "true",
        "max-players": "400",
        "query.port": str(port),
        "server-port": str(port),
    }

    lines: list[str] = []
    existing_keys: set[str] = set()
    if props_path.exists():
        with props_path.open("r", encoding="utf-8") as f:
            for raw in f.readlines():
                line = raw.rstrip("\n")
                if not line or line.startswith("#") or "=" not in line:
                    lines.append(line)
                    continue
                key, value = line.split("=", 1)
                key_stripped = key.strip()
                if key_stripped in desired:
                    lines.append(f"{key_stripped}={desired[key_stripped]}")
                    existing_keys.add(key_stripped)
                else:
                    lines.append(line)
    else:
        # If file does not exist, start with a header comment
        lines = ["#Minecraft server properties"]

    # Append missing desired keys at the end
    for k, v in desired.items():
        if k not in existing_keys:
            lines.append(f"{k}={v}")

    with props_path.open("w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")

    return props_path


def ensure_eula(server_number: int) -> Path:
    server_dir = PROJECT_ROOT / "minecraft-server" / f"server{server_number}"
    eula_path = server_dir / "eula.txt"
    eula_path.parent.mkdir(parents=True, exist_ok=True)
    with eula_path.open("w", encoding="utf-8") as f:
        f.write("eula=true\n")
    return eula_path


def start_server_pm2(server_number: int) -> bool:
    server_dir = PROJECT_ROOT / "minecraft-server" / f"server{server_number}"
    start_script = server_dir / "start.sh"
    if not start_script.exists():
        print(f"❌ start.sh not found for server{server_number} in {server_dir}", file=sys.stderr)
        return False
    # chmod +x start.sh
    chmod_rc = subprocess.run(["chmod", "+x", "start.sh"], cwd=str(server_dir)).returncode
    if chmod_rc != 0:
        print(f"❌ chmod +x failed for server{server_number}", file=sys.stderr)
        return False
    name = f"sn114-{server_number}"
    # If a pm2 process with the same name exists, restart it; otherwise start a new one
    exists_rc = subprocess.run(["pm2", "describe", name], cwd=str(server_dir), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode
    if exists_rc == 0:
        pm2_rc = subprocess.run(["pm2", "restart", name], cwd=str(server_dir)).returncode
        if pm2_rc != 0:
            print(f"❌ pm2 restart failed for {name}", file=sys.stderr)
            return False
        print(f"🔁 Restarted pm2 process {name}")
    else:
        pm2_rc = subprocess.run(["pm2", "start", "start.sh", "--name", name], cwd=str(server_dir)).returncode
        if pm2_rc != 0:
            print(f"❌ pm2 start failed for server{server_number}", file=sys.stderr)
            return False
        print(f"🚀 Started server{server_number} with pm2 ({name})")
    return True


def update_project_and_plugin() -> bool:
    """Git pull the project and update Level114.jar in server1."""
    try:
        # Git pull the project
        print("🔄 Updating project with git pull...")
        git_rc = subprocess.run(["git", "pull"], cwd=str(PROJECT_ROOT)).returncode
        if git_rc != 0:
            print(f"❌ Git pull failed (exit {git_rc})", file=sys.stderr)
            return False
        print("✅ Git pull completed")

        # Copy Level114.jar to server1/plugins/
        plugin_source = PROJECT_ROOT / "plugins" / "Level114.jar"
        plugin_dest = PROJECT_ROOT / "minecraft-server" / "server1" / "plugins" / "Level114.jar"
        
        if not plugin_source.exists():
            print(f"❌ Plugin source not found: {plugin_source}", file=sys.stderr)
            return False
        
        plugin_dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(str(plugin_source), str(plugin_dest))
        print(f"✅ Updated {plugin_dest}")
        
        return True
    except Exception as e:
        print(f"❌ Failed to update project and plugin: {e}", file=sys.stderr)
        return False


def ensure_server_directory(server_number: int) -> Path:
    """Ensure minecraft-server/server{N} exists; if missing, copy from server1."""
    base_dir = PROJECT_ROOT / "minecraft-server"
    server_dir = base_dir / f"server{server_number}"
    if server_dir.exists():
        return server_dir
    template_dir = base_dir / "server1"
    if not template_dir.exists():
        raise FileNotFoundError(f"Template directory not found: {template_dir}")
    shutil.copytree(str(template_dir), str(server_dir))
    return server_dir


def restart_server_pm2(server_number: int) -> bool:
    """Restart existing pm2 process for serverN; fallback to start if missing."""
    server_dir = PROJECT_ROOT / "minecraft-server" / f"server{server_number}"
    name = f"sn114-{server_number}"
    rc = subprocess.run(["pm2", "restart", name], cwd=str(server_dir)).returncode
    if rc == 0:
        print(f"🔁 Restarted pm2 process {name} to apply new plugin config")
        return True
    print(f"⚠️  pm2 restart failed for {name}, attempting start instead...")
    return start_server_pm2(server_number)


def main() -> int:
    parser = argparse.ArgumentParser(description="Level114 bulk auto registration")
    parser.add_argument("minecraft_hostname", type=str, help="Minecraft host/IP")
    parser.add_argument("wallet_start", type=int, help="Start wallet number (inclusive)")
    parser.add_argument("wallet_end", type=int, help="End wallet number (inclusive)")
    parser.add_argument("action", type=str, nargs="?", default="register", choices=["register", "unregister"], help="Action to perform: register or unregister (default: register)")
    args = parser.parse_args()

    hostname = args.minecraft_hostname
    start = args.wallet_start
    end = args.wallet_end
    action = args.action
    if end < start:
        print("End wallet number must be >= start", file=sys.stderr)
        return 2

    miner_py = PROJECT_ROOT / "neurons" / "miner.py"
    credentials_dir = PROJECT_ROOT / "credentials"
    credentials_dir.mkdir(exist_ok=True)

    overall_success = True

    # Pre-processing: update project and plugin
    print("================================================================")
    print("🔄 Pre-processing: updating project and plugin...")
    if not update_project_and_plugin():
        print("❌ Pre-processing failed, aborting", file=sys.stderr)
        return 1

    for wallet_number in range(start, end + 1):
        wallet_name, hotkey_name = compute_wallet_names(wallet_number)
        port = compute_port(wallet_number)

        print("================================================================")
        print(f"{action.title()}ing {wallet_name}.{hotkey_name} on {hostname}:{port}")

        # 1) Ensure server directory exists (copy from server1 if missing)
        try:
            ensured_dir = ensure_server_directory(wallet_number)
            print(f"✅ Ensured server directory at {ensured_dir}")
        except Exception as e:
            print(f"❌ Failed ensuring server{wallet_number} directory: {e}", file=sys.stderr)
            overall_success = False
            continue

        # 2) Ensure server configs
        try:
            props_path = ensure_server_properties(wallet_number, port)
            eula_path = ensure_eula(wallet_number)
            print(f"✅ Ensured properties at {props_path}")
            print(f"✅ Ensured EULA at {eula_path}")
        except Exception as e:
            print(f"❌ Failed preparing server{wallet_number} config: {e}", file=sys.stderr)
            overall_success = False
            continue

        # 3) Start server via pm2
        if not start_server_pm2(wallet_number):
            overall_success = False
            continue

        # 4) Wait for server to be fully up
        print("⏳ Waiting 20 seconds for server to start...")
        time.sleep(20)

        rc = run_registration(miner_py, hostname, wallet_name, hotkey_name, port, action)
        if rc != 0:
            print(f"❌ {action.title()} failed for wallet {wallet_number} (exit {rc})", file=sys.stderr)
            overall_success = False
            continue

        # Only process credentials and config for registration
        if action == "register":
            cred_json = find_credentials_json(credentials_dir, wallet_name, hotkey_name, hostname)
            if not cred_json or not cred_json.exists():
                print(
                    f"❌ Credentials JSON not found for wallet {wallet_number}; expected after successful registration",
                    file=sys.stderr,
                )
                overall_success = False
                continue

            creds = load_credentials(cred_json)
            server_id = str(creds.get("server_id", ""))
            api_token = str(creds.get("api_token", ""))
            collector_url = str(creds.get("collector_url", "https://collector.level114.io"))

            if not server_id or not api_token:
                print(f"❌ Incomplete credentials for wallet {wallet_number}", file=sys.stderr)
                overall_success = False
                continue

            try:
                config_path = update_plugin_config(wallet_number, collector_url, server_id, api_token)
                print(f"✅ Updated {config_path}")
                # Restart server to apply updated plugin config
                if not restart_server_pm2(wallet_number):
                    print(f"❌ Failed to restart pm2 process for server{wallet_number}", file=sys.stderr)
                    overall_success = False
                else:
                    print("⏳ Waiting 15 seconds after restart to apply plugin config...")
                    time.sleep(15)
            except Exception as e:
                print(f"❌ Failed updating config.yml for server{wallet_number}: {e}", file=sys.stderr)
                overall_success = False
                continue

    print("================================================================")
    if overall_success:
        if action == "register":
            print("🎉 Completed auto registration and plugin configuration updates")
        else:
            print("🎉 Completed auto unregistration")
        return 0
    else:
        print("⚠️  Completed with some errors; see logs above", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())