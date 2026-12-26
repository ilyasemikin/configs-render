import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import tomllib


def main():
    image = sys.argv[1]
    value = 'quote " slash \\ newline\nПривет ${UNTOUCHED}'
    environment = dict(os.environ, API_TOKEN=value, RPC_SECRET=value,
                       PUBLIC_URL="https://example.test", HEALTH_URL="https://example.test/health")
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        examples = Path(__file__).resolve().parents[2] / "examples/compose"
        shutil.copytree(examples, root, dirs_exist_ok=True)
        command = ["docker", "run", "--rm", "--user", f"{os.getuid()}:{os.getgid()}",
                   "--mount", f"type=bind,src={root},dst=/work"]
        for name in ("API_TOKEN", "RPC_SECRET", "PUBLIC_URL", "HEALTH_URL"):
            command.extend(["--env", name])
        subprocess.run(command + [image], env=environment, check=True)
        assert json.loads((root / "configs/appsettings.json").read_text())["ApiToken"] == value
        assert tomllib.loads((root / "configs/garage.toml").read_text())["rpc_secret"] == value
        assert 'curl --fail "$endpoint"' in (root / "configs/healthcheck.sh").read_text()
        output = root / "configs/appsettings.json"
        original = output.read_bytes()
        result = subprocess.run(command + [image], env=dict(environment, API_TOKEN=""),
                                capture_output=True, text=True)
        assert result.returncode == 1, result
        assert "empty environment variable: API_TOKEN" in result.stderr
        assert output.read_bytes() == original


if __name__ == "__main__":
    main()
