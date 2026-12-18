"""Echo the IDs sent to a fake CLI, or replay a delayed/malformed receipt."""
import json
import os


def receipt(prompt):
    marker = "Return these two fields unchanged in the final JSON result: "
    if marker not in prompt:
        return {}
    return json.loads(os.environ.get("FAKE_RECEIPT") or prompt.rsplit(marker, 1)[1].splitlines()[0])
