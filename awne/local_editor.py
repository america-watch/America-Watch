"""Optional isolated CPU experiment. No install, model download or network calls."""
from hashlib import file_digest
import json
from pathlib import Path
import subprocess

MODEL_SHA = "6a1a2eb6d15622bf3c96857206351ba97e1af16c30d7a74ee38970e434e9407e"


def local_editor(path):
    model = Path(path).resolve()
    with model.open("rb") as stream:
        if file_digest(stream, "sha256").hexdigest() != MODEL_SHA:
            raise ValueError("wrong_model")

    def generate(prompt, text):
        try:
            result = subprocess.run(
                ["node", str(Path(__file__).with_suffix(".mjs")), str(model)],
                input=json.dumps(dict(prompt=prompt, text=text)), text=True,
                capture_output=True, timeout=120, check=True,
            )
            return json.loads(result.stdout)
        except subprocess.TimeoutExpired:
            raise TimeoutError("local_timeout") from None
        except (subprocess.CalledProcessError, json.JSONDecodeError):
            raise ValueError("local_generation_failed") from None

    return generate
