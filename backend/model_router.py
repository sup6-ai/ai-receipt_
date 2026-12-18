# Module for local server-side RouteLLM BERT prompt-difficulty scoring and MiniLM semantic encoding, keeping inference models decoupled from generation providers.
"""Server-side RouteLLM BERT scoring, independent of generation providers.
Score follows upstream BERTRouter: 1 - P(tie or weaker wins). See NOTICE.
No routing on truncated input or on unavailable/unvalidated policies.
"""
# Import standard-library modules: os (env var lookups), math (finiteness validation), threading (non-blocking concurrency guard), and logging (startup/load diagnostics).
import os, math, threading, logging
# Import Path to construct filesystem paths to model config and revision receipt files cleanly across OSes.
from pathlib import Path

# Create a module-scoped logger named after this module so model loading warnings are attributable in logs.
log = logging.getLogger(__name__)

# Why we need it: Encapsulates the local RouteLLM BERT sequence-classification model, tokenizer, revision metadata, and non-blocking inference lock.
# What it does: Loads a local SafeTensors checkpoint from disk and scores prompt complexity in [0, 1] without truncating long inputs.
class Router:
    # Why we need it: Initializes an unloaded Router instance before `load()` is called so callers safely get `None` if no model is configured.
    # What it does: Clears model/tokenizer/revision fields and creates a single-permit semaphore to prevent concurrent CPU inference contention.
    def __init__(self):
        # Start with both the model and tokenizer unset until `load()` succeeds.
        self.model = self.tokenizer = None
        # Limit inference to one active call at a time using a non-blocking semaphore so slow requests drop routing rather than queueing.
        self.lock = threading.BoundedSemaphore(1)
        # Track the verified checkpoint revision string loaded from `AI_RECEIPT_REVISION`.
        self.revision = None

    # Why we need it: Loads the offline RouteLLM BERT classifier and records its revision so `select_model` can verify policy-to-router alignment.
    # What it does: Reads `ROUTER_MODEL_DIR`, loads the local tokenizer and 3-label SafeTensors model in eval mode, reads `AI_RECEIPT_REVISION`, and configures PyTorch CPU threads.
    def load(self):
        # Read the configured directory path for the local RouteLLM checkpoint from the environment.
        path = os.getenv('ROUTER_MODEL_DIR')
        # Exit early without error when no router model directory is configured.
        if not path:
            # Leave the router in its unloaded state so routing stays disabled.
            return
        # Guard imports and disk loading so missing dependencies or corrupt files do not crash server startup.
        try:
            # Import PyTorch lazily so the server can run without ML dependencies when routing is disabled.
            import torch
            # Import Hugging Face tokenizer and sequence-classification loader lazily for the same startup reason.
            from transformers import AutoTokenizer, AutoModelForSequenceClassification
            # Load the tokenizer strictly from local files with remote code execution disabled for security and offline determinism.
            self.tokenizer = AutoTokenizer.from_pretrained(path, local_files_only=True, trust_remote_code=False)
            # Load the SafeTensors classifier weights strictly from disk with remote code disabled and switch to inference-only `.eval()` mode.
            self.model = AutoModelForSequenceClassification.from_pretrained(path, local_files_only=True, trust_remote_code=False, use_safetensors=True).eval()
            # Verify the checkpoint matches RouteLLM's expected 3-class head (strong wins, tie, weaker wins).
            if self.model.config.num_labels != 3:
                # Reject incompatible checkpoints rather than misinterpreting class 0 probabilities.
                raise ValueError('Unexpected RouteLLM checkpoint labels')
            # Read and strip the pinned revision receipt file so downstream routing can match against policy `router_revision`.
            self.revision = Path(path, 'AI_RECEIPT_REVISION').read_text().strip()
            # Cap PyTorch intra-op CPU threads (defaulting to 2, minimum 1) to keep scoring latency predictable on shared hosts.
            torch.set_num_threads(max(1, int(os.getenv('ROUTER_CPU_THREADS', '2'))))
        # Catch any missing library, I/O failure, or validation error during model initialization.
        except Exception as exc:
            # Reset both model and tokenizer to `None` so half-loaded state is never used.
            self.model = self.tokenizer = None
            # Log only the exception class name to avoid leaking local filesystem details or noisy tracebacks.
            log.warning('Router unavailable (%s); retain existing model', type(exc).__name__)

    # Why we need it: Computes the RouteLLM probability score used to decide whether a prompt can be downgraded to a smaller model tier.
    # What it does: Acquires the non-blocking lock, tokenizes `prompt` without truncation, runs inference if within token limits, and returns `probs[0, 0]` or `None`.
    def score(self, prompt):
        # Skip scoring immediately if no model is loaded, the prompt is empty, or another request already holds the inference semaphore.
        if self.model is None or not prompt or not self.lock.acquire(blocking=False):
            # Return `None` so callers fall back to no-routing instead of blocking or guessing.
            return None
        # Wrap inference in try/except/finally to ensure exceptions return `None` and the semaphore is always released.
        try:
            # Import PyTorch inside the guarded block for tensor inference context management.
            import torch
            # Tokenize the full prompt into PyTorch tensors with truncation disabled so long prompts are never silently clipped.
            encoded = self.tokenizer(prompt, return_tensors='pt', truncation=False, verbose=False)
            # Determine the strictest sequence length supported by both the tokenizer and the model's positional embeddings.
            limit = min(self.tokenizer.model_max_length, self.model.config.max_position_embeddings)
            # Refuse to score inputs exceeding the model's context window because truncated scoring can misroute critical trailing instructions.
            if encoded['input_ids'].shape[-1] > limit:
                # Signal that no valid score could be computed for this oversized prompt.
                return None
            # Disable autograd tracking to reduce memory usage and speed up forward-pass scoring.
            with torch.inference_mode():
                # Run the forward pass and apply softmax across the 3 logits to obtain normalized class probabilities.
                probs = self.model(**encoded).logits.softmax(dim=-1)
                # Extract index 0 (`1 - P(tie or weaker wins)`, i.e. strong-model win probability) as a Python float.
                result = float(probs[0, 0])
            # Return the score only if it is a finite probability within `[0, 1]`; otherwise discard it.
            return result if math.isfinite(result) and 0 <= result <= 1 else None
        # Suppress runtime inference errors so routing failures never break request handling.
        except Exception:
            # Fall back to `None` on any unexpected tensor or tokenizer error.
            return None
        # Always release the semaphore permit acquired in the guard above.
        finally:
            # Free the single inference slot for subsequent requests.
            self.lock.release()

# Instantiate the shared singleton Router used by the backend service.
router = Router()


# Why we need it: Encapsulates the local MiniLM sentence encoder used for semantic similarity and semantic response-cache matching.
# What it does: Loads a 384-dimensional local transformer encoder and produces L2-normalized mean-pooled embeddings without truncating inputs.
class SemanticEncoder:
    """Server-side MiniLM, loaded once. No truncation of unseen instructions."""
    # Why we need it: Initializes an unloaded SemanticEncoder instance with a non-blocking concurrency semaphore.
    # What it does: Sets model, tokenizer, and revision to `None` and creates a 1-permit `BoundedSemaphore`.
    def __init__(self):
        # Leave model and tokenizer unset until `load()` completes successfully.
        self.model=self.tokenizer=None
        # Track the local model's `AI_RECEIPT_REVISION` identifier.
        self.revision=None
        # Guard inference with a single-permit semaphore so concurrent requests skip encoding instead of queuing.
        self.lock=threading.BoundedSemaphore(1)
    # Why we need it: Loads the offline MiniLM model and its `max_seq_length` limit once at startup or reload time.
    # What it does: Reads `MATCH_EMBEDDING_MODEL_DIR`, verifies the 384-d hidden size, parses `sentence_bert_config.json`, and stores the revision receipt.
    def load(self):
        # Import json lazily since it is only needed here to read the sentence-transformers config file.
        import json
        # Read the configured directory path for the local MiniLM embedding model.
        path=os.getenv('MATCH_EMBEDDING_MODEL_DIR')
        # Exit early without error if no embedding model directory is configured.
        if not path:
            # Keep the encoder disabled when the environment variable is unset or empty.
            return
        # Guard imports, model loading, and config parsing so startup stays resilient when the model is absent.
        try:
            # Import Hugging Face tokenizer and base AutoModel lazily.
            from transformers import AutoTokenizer,AutoModel
            # Load the tokenizer strictly from local disk without trusting remote code.
            self.tokenizer=AutoTokenizer.from_pretrained(path,local_files_only=True,trust_remote_code=False)
            # Load the SafeTensors transformer backbone strictly from disk in evaluation mode.
            self.model=AutoModel.from_pretrained(path,local_files_only=True,trust_remote_code=False,use_safetensors=True).eval()
            # Ensure the loaded encoder outputs the 384-dimensional vectors expected by the vector store (`minilm-v2`).
            if self.model.config.hidden_size!=384:
                # Abort loading if a mismatched checkpoint dimension is encountered.
                raise ValueError('Unexpected encoder dimension')
            # Read the model's exact maximum sequence length from `sentence_bert_config.json` to enforce no-truncation checks.
            self.limit=int(json.loads(Path(path,'sentence_bert_config.json').read_text())['max_seq_length'])
            # Read and strip the local revision receipt file for provenance tracking.
            self.revision=Path(path,'AI_RECEIPT_REVISION').read_text().strip()
        # Catch any missing package, file error, or dimension mismatch during encoder setup.
        except Exception as exc:
            # Clear both model and tokenizer so callers fall back to lexical similarity cleanly.
            self.model=self.tokenizer=None
            # Log only the exception class name when the optional semantic encoder cannot be loaded.
            log.warning('Semantic encoder unavailable (%s)',type(exc).__name__)
    # Why we need it: Converts input text into a normalized 384-d embedding vector for cosine similarity comparisons.
    # What it does: Acquires the non-blocking lock, checks sequence length against `self.limit`, mean-pools token hidden states with attention masking, and L2-normalizes.
    def encode(self,value):
        # Return immediately if the encoder is not loaded or another thread already holds the inference lock.
        if self.model is None or not self.lock.acquire(blocking=False):
            # Signal to callers that semantic encoding was skipped so they can fall back to lexical matching.
            return None
        # Wrap tokenization and tensor math so errors fail safely and the semaphore is always released.
        try:
            # Import PyTorch lazily for tensor inference.
            import torch
            # Import PyTorch functional helpers for L2 vector normalization.
            import torch.nn.functional as F
            # Tokenize the input string without truncation so unseen tail instructions are never silently dropped.
            inputs=self.tokenizer(value,return_tensors='pt',truncation=False,verbose=False)
            # Reject inputs longer than `self.limit` rather than computing an embedding over truncated text.
            if inputs['input_ids'].shape[-1]>self.limit:
                # Return `None` so callers do not store or match incomplete semantic vectors.
                return None
            # Run the forward pass with gradient computation disabled.
            with torch.inference_mode():
                # Extract per-token contextual embeddings `(batch, seq_len, hidden_size)` from the final transformer layer.
                hidden=self.model(**inputs).last_hidden_state
                # Expand the 2D attention mask to match `hidden` dimensions as floats so padding tokens contribute zero weight.
                mask=inputs['attention_mask'].unsqueeze(-1).expand(hidden.size()).float()
                # Compute attention-masked mean pooling across sequence tokens, clamping the denominator to avoid division by zero.
                pooled=(hidden*mask).sum(1)/mask.sum(1).clamp(min=1e-9)
                # L2-normalize the pooled embedding along feature dimension 1 and convert the single row to a Python list of floats.
                v=F.normalize(pooled,p=2,dim=1)[0].tolist()
            # Return the embedding only if it has length 384 and contains solely finite numbers.
            return v if len(v)==384 and all(math.isfinite(x) for x in v) else None
        # Catch any runtime tokenization or PyTorch error so encoding remains best-effort.
        except Exception:
            # Fall back to `None` when encoding fails.
            return None
        # Ensure the semaphore is always released regardless of early return or exception.
        finally:
            # Release the single-permit lock so future requests can encode.
            self.lock.release()

# Instantiate the shared singleton SemanticEncoder used across the backend.
semantic_encoder=SemanticEncoder()
