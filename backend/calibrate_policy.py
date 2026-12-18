# Module-level docstring explaining that this script calibrates and validates a provider-specific model routing policy from labelled coding tasks.
"""Generate a reviewable, provider-specific policy from evaluated coding tasks."""

# Import standard-library utilities: argparse (CLI parsing), hashlib (SHA-256 evaluation ID), json (JSON/JSONL I/O), and re (platform name validation).
import argparse, hashlib, json, re
# Import Path for convenient UTF-8 file reading and exclusive file creation.
from pathlib import Path
# Import `choose` from `evaluate_router` to search for routing thresholds satisfying quality and tier coverage targets.
from evaluate_router import choose
# Import the singleton `router` from `model_router` to score task prompts and read `router.revision`.
from model_router import router
# Import `safe_routing_text` from `privacy` to reject sensitive/PII inputs before calibrating routing policies.
from privacy import safe_routing_text


# Why we need it: Routing policies require empirical calibration on non-sensitive tasks with held-out validation before they can be reviewed or deployed.
# What it does: Validates the dataset and 3-tier model catalog, scores every prompt with `router`, runs threshold selection via `choose`, and returns `(policy_dict, evaluation_metrics)`.
def create(dataset, catalog, target):
    # Import `Settings` locally to avoid circular imports or heavy app initialization until policy assembly.
    from function import Settings

    # Enforce that the target pass-rate quality threshold lies in the half-open interval `(0, 1]`.
    if not 0 < target <= 1:
        # Reject invalid quality targets immediately.
        raise ValueError("Set a quality target in (0,1]")
    # Extract the target platform identifier from the catalog metadata.
    platform = catalog["platform"]
    # Validate that `platform` matches the strict lowercase/alphanumeric/underscore/hyphen naming constraint (1-60 chars).
    if not re.fullmatch("[a-z0-9_-]{1,60}", platform):
        # Reject malformed or unsafe platform identifiers.
        raise ValueError("Invalid platform")
    # Retrieve the mapping of model names to their tier and billing specifications.
    models = catalog["models"]
    # Invert the catalog to map each tier (`small`, `moderate`, `strong`) to its model name.
    tiers = {spec["tier"]: name for name, spec in models.items()}
    # Verify there is exactly one token-billed, non-empty model name for each of the three required tiers.
    if (
        set(tiers) != {"small", "moderate", "strong"}
        or len(models) != 3
        or any(not name or spec["billing"] != "token" for name, spec in models.items())
    ):
        # Fail fast if the catalog does not define a complete 3-tier token-priced lineup.
        raise ValueError("Evaluate one token-priced model per tier")
    # Initialize separate lists for calibration and held-out test evaluation rows.
    groups = {"calibration": [], "test": []}
    # Track whitespace-normalized prompts to prevent duplicate tasks from skewing evaluation or leaking across splits.
    seen = set()
    # Parse each non-blank line in the JSONL dataset string.
    for line in dataset.splitlines():
        # Skip empty or whitespace-only lines in the JSONL input.
        if not line.strip():
            continue
        # Decode the JSON object representing one evaluated coding task.
        row = json.loads(line)
        # Extract the task prompt text to validate and score.
        prompt = row["prompt"]
        # Reject any prompt containing sensitive data flagged by the privacy filter.
        if not safe_routing_text(prompt):
            raise ValueError("Use non-sensitive evaluation inputs")
        # Normalize internal whitespace to detect near-identical duplicate prompts.
        key = " ".join(prompt.split())
        # Ensure the prompt is unique, matches the catalog's platform, and has boolean pass/fail outcomes for every catalog model.
        if (
            key in seen
            or row["platform"] != platform
            or set(row["passed"]) != set(models)
            or any(type(v) != bool for v in row["passed"].values())
        ):
            raise ValueError("Duplicate task or mismatched evaluation")
        # Record the normalized prompt as seen.
        seen.add(key)
        # Compute the central router's complexity/difficulty score for this prompt.
        score = router.score(prompt)
        # Abort if the router fails to produce a score for any task.
        if score is None:
            raise ValueError("Cannot score evaluation task")
        # Append the scored task with per-tier boolean pass flags (`small_ok`, `moderate_ok`, `strong_ok`) to its designated split (`calibration` or `test`).
        groups[row["split"]].append(
            {
                "score": score,
                **{tier + "_ok": row["passed"][name] for tier, name in tiers.items()},
            }
        )
    # Require at least 30 tasks in both `calibration` and `test` splits for statistical reliability.
    if min(map(len, groups.values())) < 30:
        raise ValueError("At least 30 tasks per split are required for this evaluator")
    # Search for optimal `small_max` and `moderate_max` cutoffs on `calibration` and verify on `test`.
    result = choose(groups["calibration"], groups["test"], target)
    # Refuse to generate a policy if no candidate thresholds met the held-out quality and tier coverage criteria.
    if not result or not result["passes_target"]:
        raise ValueError(
            "No policy passed the held-out quality and tier coverage checks"
        )
    # Derive a deterministic SHA-256 `evaluation_id` binding the exact dataset, catalog, target, and router revision together.
    eid = hashlib.sha256(
        json.dumps([dataset, catalog, target, router.revision], sort_keys=True).encode()
    ).hexdigest()
    # Construct the routing rule payload containing provenance metadata and selected score thresholds.
    rules = dict(
        evaluation_id=eid,
        router_revision=router.revision,
        small_max=result["small_max"],
        moderate_max=result["moderate_max"],
    )
    # Validate and structure the policy output using `Settings` so it matches the runtime config schema.
    policy = Settings(
        # Enable routing in the generated candidate policy fragment.
        routing_enabled=True,
        # Attach `evaluation_id` to every model entry in the platform's catalog for auditability.
        model_catalogue={
            platform: {
                name: spec | {"evaluation_id": eid} for name, spec in models.items()
            }
        },
        # Store the calibrated thresholds under the platform's routing policy key.
        routing_policies={platform: rules},
    )
    # Serialize only the three routing-related `Settings` fields alongside the evaluation metrics.
    return policy.model_dump(
        include={"routing_enabled", "model_catalogue", "routing_policies"}
    ), result


# Execute the CLI workflow only when invoked directly as a script.
if __name__ == "__main__":
    # Build the CLI parser using the module docstring as help description.
    p = argparse.ArgumentParser(description=__doc__)
    # Positional path to the JSONL file of labelled coding tasks.
    p.add_argument("tasks", type=Path)
    # Positional path to the JSON file defining the platform's 3-tier model catalog.
    p.add_argument("catalogue", type=Path)
    # Required float quality target (between 0 and 1) used to select thresholds.
    p.add_argument("--quality-target", type=float, required=True)
    # Required output path for writing the generated candidate policy JSON (must not already exist).
    p.add_argument("--candidate", type=Path, required=True)
    # Parse all CLI arguments.
    a = p.parse_args()
    # Load the central router model into memory before scoring prompts.
    router.load()
    # Exit immediately with an informative message if the central router has not been provisioned.
    if router.model is None:
        raise SystemExit("Provision the central router first")
    # Read input files (handling optional UTF-8 BOM via `utf-8-sig`) and generate the calibrated policy and metrics.
    policy, metrics = create(
        a.tasks.read_text(encoding="utf-8-sig"),
        json.loads(a.catalogue.read_text(encoding="utf-8-sig")),
        a.quality_target,
    )
    # Open the candidate output path in exclusive creation mode (`"x"`) so existing files are never accidentally overwritten.
    with a.candidate.open("x", encoding="utf-8") as out:
        # Write the formatted policy JSON to disk.
        json.dump(policy, out, indent=2)
    # Print evaluation metrics as formatted JSON to stdout for operator review.
    print(json.dumps(metrics, indent=2))
