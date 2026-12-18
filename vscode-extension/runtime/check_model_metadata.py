import json
from local_agents import discover, files, safe_label

TARGETS = {
    "hawk-goshawk",
    "codex-auto-review"
}

MODEL_FIELDS = {
    "model",
    "modelid",
    "model_id",
    "model_provider",
    "provider",
    "selectedmodel",
    "chosenmodel",
    "requestedmodel",
    "requested_model",
    "responsemodel",
    "response_model",
    "billingmodel",
    "billing_model",
    "actualmodel",
    "actual_model",
    "newmodel"
}


def extract_metadata(obj, prefix=""):

    result = {}

    if not isinstance(obj, dict):
        return result

    for key, value in obj.items():

        path = f"{prefix}.{key}" if prefix else key

        if key.lower() in MODEL_FIELDS:
            if isinstance(value, str):
                result[path] = safe_label(value)

        if isinstance(value, dict):
            result.update(
                extract_metadata(value, path)
            )

    return result


registry = discover()

for agent in ("codex", "copilot"):

    roots, pattern, _ = registry[agent]
    seen = set()

    print(f"\n--- {agent.upper()} ---")

    for path in files(roots, pattern):

        if path.stat().st_size > 64 * 1024 * 1024:
            continue

        with path.open(
            encoding="utf-8",
            errors="replace"
        ) as file:

            for line in file:

                try:
                    event = json.loads(line)
                except ValueError:
                    continue

                metadata = extract_metadata(event)

                if not any(
                    value.lower() in TARGETS
                    for value in metadata.values()
                ):
                    continue

                result = {
                    "event_type": event.get("type"),
                    "metadata": metadata
                }

                signature = json.dumps(
                    result, sort_keys=True
                )

                if signature not in seen:
                    seen.add(signature)
                    print(json.dumps(result, indent=2))

    print("Unique matching events:", len(seen))
    