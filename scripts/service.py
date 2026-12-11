"""Install the launch agent with paths specific to this checkout."""

import os
import plistlib
import subprocess
import sys
from pathlib import Path


def main(action):
    root = Path.cwd()
    label = "com.jarvis.agent"
    domain = f"gui/{os.getuid()}"
    target = Path.home() / "Library/LaunchAgents" / f"{label}.plist"
    if action == "uninstall-service":
        loaded = subprocess.run(
            ["launchctl", "print", f"{domain}/{label}"],
            capture_output=True,
            check=False,
        )
        if loaded.returncode == 0:
            subprocess.run(["launchctl", "bootout", f"{domain}/{label}"], check=True)
        target.unlink(missing_ok=True)
        return
    spec = plistlib.loads((root / "scripts" / target.name).read_bytes())
    spec.update(
        WorkingDirectory=str(root),
        StandardOutPath=str(root / "data/logs/service.log"),
        StandardErrorPath=str(root / "data/logs/service-error.log"),
    )
    spec["ProgramArguments"][0] = str(root / ".venv/bin/uvicorn")
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(plistlib.dumps(spec))
    subprocess.run(["launchctl", "bootstrap", domain, str(target)], check=True)


if __name__ == "__main__":
    main(sys.argv[1])
