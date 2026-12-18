"""Generate a reviewable, provider-specific policy from evaluated coding tasks."""

import argparse
import hashlib
import json
import re
from pathlib import Path

from evaluate_router import choose
from model_router import router
from privacy import safe_routing_text


def create(dataset, catalog, target):
    # dataset contains one JSON task per line. catalog describes the models.
    # A target of 0.9 means at least 90% of routed tasks must pass.
    from function import Settings

    if not 0 < target <= 1:
        raise ValueError("Set a quality target in (0,1]")

    # Provider IDs allow 1 to 60 lowercase letters, digits, underscores or hyphens.
    platform = catalog["platform"]
    if not re.fullmatch("[a-z0-9_-]{1,60}", platform):
        raise ValueError("Invalid platform")
    models = catalog["models"]

    # Map each tier to its model name. Checking both the tier names and the
    # model count ensures exactly one token-priced model per tier.
    tiers = {spec["tier"]: name for name, spec in models.items()}
    if (
        set(tiers) != {"small", "moderate", "strong"}
        or len(models) != 3
        or any(not name or spec["billing"] != "token" for name, spec in models.items())
    ):
        raise ValueError("Evaluate one token-priced model per tier")

    # Use calibration tasks to choose cutoffs and separate test tasks to check them.
    groups = {"calibration": [], "test": []}
    seen = set()
    for line in dataset.splitlines():
        if not line.strip():
            continue

        # Parse one task with its prompt, platform, split and results by model.
        row = json.loads(line)
        prompt = row["prompt"]
        if not safe_routing_text(prompt):
            raise ValueError("Use non-sensitive evaluation inputs")

        # Collapse whitespace to catch duplicates across both splits. Preserve the
        # original prompt for scoring so code indentation stays intact.
        key = " ".join(prompt.split())
        if (
            key in seen
            or row["platform"] != platform
            or set(row["passed"]) != set(models)
            # Require JSON booleans because Python also considers 1 equal to True.
            or any(type(v) != bool for v in row["passed"].values())
        ):
            raise ValueError("Duplicate task or mismatched evaluation")
        seen.add(key)

        # The router scores the prompt. The dataset supplies the actual pass/fail results.
        score = router.score(prompt)
        if score is None:
            raise ValueError("Cannot score evaluation task")

        # ** merges the generated fields (small_ok, moderate_ok, strong_ok)
        # into the score dictionary in the format choose() expects.
        groups[row["split"]].append(
            {
                "score": score,
                **{tier + "_ok": row["passed"][name] for tier, name in tiers.items()},
            }
        )

    # map(len, ...) counts tasks in each split. Even the smaller split needs 30.
    if min(map(len, groups.values())) < 30:
        raise ValueError("At least 30 tasks per split are required for this evaluator")

    # choose() returns None if no cutoffs qualify on calibration data.
    # The test split must also meet the target and use all three tiers.
    result = choose(groups["calibration"], groups["test"], target)
    if not result or not result["passes_target"]:
        raise ValueError(
            "No policy passed the held-out quality and tier coverage checks"
        )

    # Fingerprint the inputs to link the models and rules to one evaluation.
    # Sorting keys makes catalog key order irrelevant. encode() produces bytes
    # for SHA-256 and hexdigest() converts the hash to a printable ID.
    eid = hashlib.sha256(
        json.dumps([dataset, catalog, target, router.revision], sort_keys=True).encode()
    ).hexdigest()

    # Scores below small_max use small. Remaining scores below moderate_max
    # use moderate. Scores at or above moderate_max use strong.
    rules = dict(
        evaluation_id=eid,
        router_revision=router.revision,
        small_max=result["small_max"],
        moderate_max=result["moderate_max"],
    )

    # Validate the candidate with the application settings. The | operator
    # adds the evaluation ID to a copy of each model specification.
    policy = Settings(
        routing_enabled=True,
        model_catalogue={
            platform: {
                name: spec | {"evaluation_id": eid} for name, spec in models.items()
            }
        },
        routing_policies={platform: rules},
    )

    # Export only routing settings and return the metrics separately.
    return policy.model_dump(
        include={"routing_enabled", "model_catalogue", "routing_policies"}
    ), result


if __name__ == "__main__":
    # This block runs only when launched directly. Supply the tasks and catalogue
    # paths in order, followed by the two required named flags.
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("tasks", type=Path)
    p.add_argument("catalogue", type=Path)
    p.add_argument("--quality-target", type=float, required=True)
    p.add_argument("--candidate", type=Path, required=True)
    a = p.parse_args()

    # Load the scoring model before processing tasks.
    router.load()
    if router.model is None:
        raise SystemExit("Provision the central router first")

    # utf-8-sig accepts files with or without a UTF-8 byte order mark.
    # Keep tasks as text for line-by-line parsing. The catalogue is one JSON object.
    policy, metrics = create(
        a.tasks.read_text(encoding="utf-8-sig"),
        json.loads(a.catalogue.read_text(encoding="utf-8-sig")),
        a.quality_target,
    )

    # Opening with "x" prevents overwriting an existing candidate.
    # Save the policy for review and print the metrics to the terminal.
    with a.candidate.open("x", encoding="utf-8") as out:
        json.dump(policy, out, indent=2)
    print(json.dumps(metrics, indent=2))
