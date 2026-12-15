"""Optional isolated CPU experiment. No install, model download or network calls."""
from hashlib import file_digest
import json
from pathlib import Path
import subprocess

MODEL_SHA = "6a1a2eb6d15622bf3c96857206351ba97e1af16c30d7a74ee38970e434e9407e"

QWEN3_SHA = "7485fe6f11af29433bc51cab58009521f205840f5b4ae3a32fa7f92e8534fdf5"


def local_editor(path):
    model = Path(path).resolve()
    with model.open("rb") as stream:
        digest = file_digest(stream, "sha256").hexdigest()
        if digest not in {MODEL_SHA, QWEN3_SHA}:
            raise ValueError("wrong_model")

    version = "3" if digest == QWEN3_SHA else "2.5"

    def generate(prompt, text):
        try:
            result = subprocess.run(
                ["node", str(Path(__file__).with_suffix(".mjs")), str(model), version],
                input=json.dumps(dict(prompt=prompt, text=text)), text=True,
                capture_output=True, timeout=360 if version == "3" else 120, check=True,
            )
            return json.loads(result.stdout)
        except subprocess.TimeoutExpired:
            raise TimeoutError("local_timeout") from None
        except subprocess.CalledProcessError as exc:
            reason = {20: "context_too_long", 21: "incomplete_json"}.get(exc.returncode)
            raise ValueError(reason or "local_generation_failed") from None
        except json.JSONDecodeError:
            raise ValueError("local_generation_failed") from None

    return generate
