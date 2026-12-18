# Module-level docstring describing the semantic similarity threshold calibration script using user-labelled prompt pairs and the provisioned MiniLM encoder.
"""Calibrate using YOUR labelled representative pairs; never generates labels.
Input JSONL: {"left": "...", "right": "...", "equivalent": true,
              "split": "calibration" or "test"}
Equivalent means one answer actually answers both prompts under the same context.
Run on server with already-provisioned MiniLM, no extra model installation.
"""
# Import standard-library utilities: argparse (CLI parsing), json (JSONL reading & output), and math (finiteness, nextafter, sqrt).
import argparse,json,math
# Import Path to read the input JSONL dataset cleanly from disk.
from pathlib import Path
# Import the singleton `semantic_encoder` from `model_router` to compute prompt embeddings with the provisioned MiniLM model.
from model_router import semantic_encoder
# Import `safe_routing_text` from `privacy` to reject prompts containing sensitive data prior to calibration.
from privacy import safe_routing_text


# Why we need it: Semantic caching requires a strict cosine-similarity cutoff that eliminates calibration false positives and holds up on a held-out test split.
# What it does: Validates score/label pairs across both splits, picks the tightest threshold just above the highest calibration negative, evaluates TP/FP/FN, and gates publication.
def select_cutoff(cal,test):
    # Validate every labelled `(score, label)` pair in both calibration and test splits before choosing a threshold.
    for rows in (cal,test):
        # Ensure each split contains at least one positive (`True`) and one negative (`False`) example so evaluation metrics are meaningful.
        if {label for score,label in rows}!={True,False}:
            raise ValueError('Each split must contain positive and negative labelled pairs')
        # Ensure every cosine similarity score is finite within `[-1, 1]` and every label is an actual `bool`.
        if not all(math.isfinite(score) and -1<=score<=1 and type(label) is bool for score,label in rows):
            raise ValueError('Invalid scores or labels')
    # Smallest cutoff excluding every labelled negative in calibration.
    # Step one IEEE-754 float above the highest calibration negative (clamped at >= 0.0) so no calibration negative passes `>= threshold`.
    threshold=max(0.,math.nextafter(max(s for s,y in cal if not y),math.inf))
    # Why we need it: Both `calibration` and `test` splits need identical confusion-matrix counts at the chosen `threshold`.
    # What it does: Counts total rows, true positives, false positives, and false negatives for a given split at `threshold`.
    def evaluate(rows):
        # Return summary counts using `s >= threshold` as the predicted-equivalent decision rule.
        return {'n':len(rows),'true_positive':sum(s>=threshold and y for s,y in rows),
                'false_positive':sum(s>=threshold and not y for s,y in rows),
                'false_negative':sum(s<threshold and y for s,y in rows)}
    # Compute confusion-matrix counts on the calibration split (`a`) and the held-out test split (`b`).
    a,b=evaluate(cal),evaluate(test)
    # Not proof of production quality; do not publish a failed threshold.
    # Allow publishing the threshold only if it stays in `<= 1`, captures at least one true positive in both splits, and produces zero test false positives.
    supported=threshold<=1 and a['true_positive']>0 and b['true_positive']>0 and b['false_positive']==0
    # Return the candidate threshold (or `None` when unsupported) alongside split metrics and an explicit sample-size warning.
    return {'candidate_threshold':threshold if supported else None,'calibration':a,'test':b,
            'warning':'Finite labelled sample only; not a guarantee of answer equivalence.'}


# Why we need it: Operators need a CLI command to encode a labelled JSONL file of prompt pairs and print a candidate similarity cutoff.
# What it does: Loads `semantic_encoder`, validates and embeds non-duplicate safe prompt pairs, computes cosine similarities, and prints the `select_cutoff` report as JSON.
def main():
    # Create a CLI parser using the module docstring as help text.
    p=argparse.ArgumentParser(description=__doc__)
    # Register the positional `dataset` JSONL file path argument.
    p.add_argument('dataset')
    # Parse CLI arguments from `sys.argv`.
    args=p.parse_args()
    # Load the provisioned semantic embedding model into memory.
    semantic_encoder.load()
    # Abort immediately if no semantic encoder model is available on the server.
    if semantic_encoder.model is None:
        raise SystemExit('Existing semantic encoder is unavailable')
    # Initialize split buckets for cosine similarity scores and ground-truth labels.
    groups={'calibration':[],'test':[]}
    # Track canonicalized unordered `(left, right)` prompt pairs to prevent duplicates within or across splits.
    seen=set()
    # Read the UTF-8 JSONL dataset line by line.
    for line in Path(args.dataset).read_text(encoding='utf-8').splitlines():
        # Skip blank or whitespace-only lines.
        if not line.strip():
            continue
        # Parse one JSONL record containing `left`, `right`, `equivalent`, and `split`.
        r=json.loads(line)
        # Extract the two prompt strings to compare.
        left,right=r['left'],r['right']
        # Sort `(left, right)` so swapped pairs `(A, B)` and `(B, A)` are detected as duplicates.
        key=tuple(sorted([left,right]))
        # Reject duplicate pairs, sensitive text in either prompt, non-boolean labels, or unknown split names.
        if key in seen or not safe_routing_text(left) or not safe_routing_text(right) or type(r['equivalent']) is not bool or r['split'] not in groups:
            raise SystemExit('Invalid, duplicate or sensitive example')
        # Mark this prompt pair as processed.
        seen.add(key)
        # Encode the `left` prompt into its embedding vector.
        v=semantic_encoder.encode(left)
        # Encode the `right` prompt into its embedding vector.
        w=semantic_encoder.encode(right)
        # Fail immediately if the encoder could not produce an embedding for either prompt.
        if v is None or w is None:
            raise SystemExit('Encoder could not score a pair')
        # Compute `||v|| * ||w||` (product of Euclidean norms) as the cosine similarity denominator.
        n=math.sqrt(sum(x*x for x in v)*sum(x*x for x in w))
        # Guard against division by zero if either embedding is an all-zero vector.
        if not n:
            raise SystemExit('Zero vector')
        # Compute cosine similarity clamped to `[-1, 1]` against floating-point drift and append with its boolean equivalence label.
        groups[r['split']].append((max(-1.,min(1.,sum(x*y for x,y in zip(v,w))/n)),r['equivalent']))
    # Print the encoder revision and calibration/test threshold evaluation results as pretty-printed JSON.
    print(json.dumps({'encoder_revision':semantic_encoder.revision,**select_cutoff(groups['calibration'],groups['test'])},indent=2))

# Run the calibration CLI entry point only when this script is executed directly.
if __name__=='__main__':
    main()
