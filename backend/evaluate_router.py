# Module-level docstring describing the offline router threshold-calibration script and its JSONL input format.
"""Score real evaluation examples and propose thresholds, without provider calls.
Input JSONL rows: prompt, split ('calibration'/'test'), small_ok, moderate_ok,
strong_ok (booleans from independent reviewed model task outcomes). Strong fallback
is not assumed successful. This script does not enable an organisation policy.
"""
# Import standard-library CLI parsing (argparse), JSON decoding/encoding (json), threshold pair generation (itertools), and math utilities.
import argparse, json, itertools, math
# Import Path for reading the input JSONL dataset file cleanly across platforms.
from pathlib import Path
# Import the singleton model router used to load local router weights and score prompts.
from model_router import router
# Import the defense-in-depth prompt sanitizer check to reject evaluation rows containing secrets or PII.
from privacy import safe_routing_text

# Why we need it: Candidate `(a, b)` threshold pairs must be evaluated for routing accuracy and tier distribution across a dataset split.
# What it does: Assigns each scored row to tier 0 (small), 1 (moderate), or 2 (strong) using thresholds `a` and `b`, and returns accuracy, tier counts, and sample size.
def metrics(rows, a, b):
    # Map each row's router score into tier 0 (`score < a`), tier 1 (`a <= score < b`), or tier 2 (`score >= b`).
    tiers=[0 if r['score']<a else 1 if r['score']<b else 2 for r in rows]
    # Count how many rows succeed under their assigned tier by indexing the row's outcome boolean tuple.
    successes=sum(r[('small_ok','moderate_ok','strong_ok')[i]] for r,i in zip(rows,tiers))
    # Return overall accuracy, per-tier routing counts `[small, moderate, strong]`, and total row count.
    return {'accuracy':successes/len(rows),'counts':[tiers.count(i) for i in range(3)],'n':len(rows)}

# Why we need it: Automatically finds candidate small/moderate/strong router thresholds that meet a target quality floor while minimizing expensive tier usage.
# What it does: Searches threshold pairs `(a, b)` on `cal`, selects the lowest-cost pair meeting `min_quality` with all tiers populated, and evaluates it on `test`.
def choose(cal, test, min_quality):
    # Collect sorted unique candidate threshold values from calibration scores plus near-0 and near-1 boundary points.
    values=sorted(set([0.000001,0.999999]+[r['score'] for r in cal if 0<r['score']<1]))
    # Subsample to at most 101 evenly spaced quantile points when many distinct scores exist so pair search stays fast.
    if len(values)>101:
        # Pick 101 evenly distributed indices across `values`.
        values=[values[round(i*(len(values)-1)/100)] for i in range(101)]
    # Initialize the list of feasible `(cost_proxy, -accuracy, a, b, cal_metrics)` threshold candidates.
    options=[]
    # Evaluate every ordered pair `(a, b)` with `a < b` from the candidate threshold values.
    for a,b in itertools.combinations(values,2):
        # Compute calibration accuracy and tier distribution for `(a, b)`.
        m=metrics(cal,a,b)
        # Keep only threshold pairs that meet `min_quality` and route at least one row into each of the three tiers.
        if m['accuracy']>=min_quality and all(m['counts']):
            # Record option keyed by weighted escalation cost (`2*strong + 1*moderate`) and negated accuracy as tie-breaker.
            options.append((m['counts'][2]*2+m['counts'][1],-m['accuracy'],a,b,m))
    # Return `None` when no threshold pair satisfies both the quality target and non-empty tier constraints.
    if not options:
        # Signal that calibration found no valid threshold pair.
        return None
    # Select the lowest-cost (and highest-accuracy on ties) candidate threshold pair.
    _,_,a,b,m=min(options,key=lambda r:r[:4])
    # Evaluate the chosen `(a, b)` thresholds once on the held-out `test` split.
    heldout=metrics(test,a,b)
    # Return proposed thresholds, calibration/test metrics, and whether the held-out split also passes quality and tier-coverage checks.
    return {'small_max':a,'moderate_max':b,'calibration':m,'test':heldout,'passes_target':heldout['accuracy']>=min_quality and all(heldout['counts'])}

# Why we need it: Provides the CLI entrypoint to validate an evaluation JSONL file, score prompts locally, calibrate thresholds, and print JSON results.
# What it does: Parses CLI args, loads the local router, validates and scores `calibration` and `test` splits, runs `choose`, and prints a JSON summary.
def main():
    # Create the CLI argument parser.
    p=argparse.ArgumentParser()
    # Require the path to the evaluation JSONL dataset file.
    p.add_argument('dataset')
    # Require the minimum acceptable accuracy target in `(0, 1]`.
    p.add_argument('--quality-target',type=float,required=True)
    # Parse command-line arguments into `a`.
    a=p.parse_args()
    # Validate that `--quality-target` lies in the valid probability interval `(0, 1]`.
    if not 0<a.quality_target<=1:
        # Exit with an argument error if the quality target is out of bounds.
        p.error('Quality target must be in (0,1]')
    # Load the local router model weights and configuration from disk.
    router.load()
    # Abort immediately if router weights are missing rather than scoring with an uninitialized router.
    if router.model is None:
        # Exit with a clear diagnostic message when router weights cannot be loaded.
        raise SystemExit('Router weights unavailable')
    # Initialize storage buckets for the `calibration` and `test` dataset splits.
    groups={'calibration':[],'test':[]}
    # Track seen prompt strings to reject duplicate tasks across or within splits.
    seen=set()
    # Read the UTF-8 JSONL dataset file line by line.
    for line in Path(a.dataset).read_text(encoding='utf-8').splitlines():
        # Skip blank lines in the JSONL file.
        if not line.strip():
            # Continue to the next line.
            continue
        # Parse the JSON row object from the current line.
        r=json.loads(line)
        # Extract and remove the prompt text so only outcome flags remain in `r`.
        prompt=r.pop('prompt')
        # Extract and remove the split name (`'calibration'` or `'test'`).
        split=r.pop('split')
        # Enforce valid split name, secret-free prompt text, uniqueness, and strict boolean outcome labels.
        if split not in groups or not safe_routing_text(prompt) or prompt in seen or not all(type(r.get(k)) is bool for k in ('small_ok','moderate_ok','strong_ok')):
            # Abort if any row fails schema, privacy, or deduplication validation.
            raise SystemExit('Invalid, duplicate or sensitive evaluation row')
        # Record this prompt as seen to catch any subsequent duplicates.
        seen.add(prompt)
        # Score the prompt using the local router without making external provider calls.
        score=router.score(prompt)
        # Fail if the router cannot produce a score for an evaluation prompt.
        if score is None:
            # Abort and instruct the operator to fix or curate the unscorable row.
            raise SystemExit('Unscorable evaluation prompt; curate dataset')
        # Append the outcome flags merged with the computed score to its target split bucket.
        groups[split].append(r|{'score':score})
    # Require at least 30 distinct examples in both `calibration` and `test` splits before proposing thresholds.
    if min(map(len,groups.values()))<30:
        # Exit if either split has fewer than 30 valid tasks.
        raise SystemExit('Provide at least 30 distinct tasks in each split; more needed for production evidence')
    # Run threshold search on calibration rows and validate the winning pair against held-out test rows.
    result=choose(groups['calibration'],groups['test'],a.quality_target)
    # Print the formatted JSON output with router revision, candidate thresholds/metrics, and a production-caution warning.
    print(json.dumps({'router_revision':router.revision,'result':result,'warning':'Candidate thresholds only; evaluate representative tasks, model versions and quality confidence before enabling.'},indent=2))
# Run the CLI entrypoint only when executed directly as a script.
if __name__=='__main__':
    # Invoke `main()` to run threshold evaluation.
    main()
