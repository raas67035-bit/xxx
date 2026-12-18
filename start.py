"""Start a local Shift workspace with Python 3.12, using only the standard library."""

import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import sys
import venv

ROOT = Path(__file__).resolve().parent


def main() -> None:
    if sys.version_info[:2] != (3, 12):
        raise SystemExit("Serve Python 3.12. Esegui: python3.12 start.py")
    os.chdir(ROOT)
    env = ROOT / ".venv"
    python = env / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    if not python.exists():
        print("Creazione ambiente locale…", flush=True)
        venv.create(env, with_pip=True)
    marker = env / ".shift-requirements"
    checksum = hashlib.sha256(Path("requirements.txt").read_bytes()).hexdigest()
    if not marker.exists() or marker.read_text() != checksum:
        subprocess.run(
            [str(python), "-m", "pip", "install", "-r", "requirements.txt"], check=True
        )
        marker.write_text(checksum)
    if not Path(".env").exists():
        shutil.copyfile(".env.example", ".env")
    port = str(int(os.getenv("SHIFT_PORT", "8080")))
    print(
        f"Apri http://localhost:{port}/login quando il server è avviato. Ctrl+C per uscire.",
        flush=True,
    )
    os.execv(
        str(python),
        [
            str(python),
            "-m",
            "uvicorn",
            "app.main:app",
            "--host",
            "127.0.0.1",
            "--port",
            port,
            "--no-access-log",
        ],
    )


if __name__ == "__main__":
    main()
