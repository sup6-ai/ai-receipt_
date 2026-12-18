"""Server-side RouteLLM BERT scoring, independent of generation providers.
Score follows upstream BERTRouter: 1 - P(tie or weaker wins). See NOTICE.
No routing on truncated input or on unavailable/unvalidated policies.
"""
import os, math, threading, logging
from pathlib import Path

log = logging.getLogger(__name__)

class Router:
    def __init__(self):
        self.model = self.tokenizer = None
        self.lock = threading.BoundedSemaphore(1)
        self.revision = None

    def load(self):
        path = os.getenv('ROUTER_MODEL_DIR')
        if not path:
            return
        try:
            import torch
            from transformers import AutoTokenizer, AutoModelForSequenceClassification
            self.tokenizer = AutoTokenizer.from_pretrained(path, local_files_only=True, trust_remote_code=False)
            self.model = AutoModelForSequenceClassification.from_pretrained(path, local_files_only=True, trust_remote_code=False, use_safetensors=True).eval()
            if self.model.config.num_labels != 3:
                raise ValueError('Unexpected RouteLLM checkpoint labels')
            self.revision = Path(path, 'AI_RECEIPT_REVISION').read_text().strip()
            torch.set_num_threads(max(1, int(os.getenv('ROUTER_CPU_THREADS', '2'))))
        except Exception as exc:
            self.model = self.tokenizer = None
            log.warning('Router unavailable (%s); retain existing model', type(exc).__name__)

    def score(self, prompt):
        if self.model is None or not prompt or not self.lock.acquire(blocking=False):
            return None
        try:
            import torch
            encoded = self.tokenizer(prompt, return_tensors='pt', truncation=False, verbose=False)
            limit = min(self.tokenizer.model_max_length, self.model.config.max_position_embeddings)
            if encoded['input_ids'].shape[-1] > limit:
                return None
            with torch.inference_mode():
                probs = self.model(**encoded).logits.softmax(dim=-1)
                result = float(probs[0, 0])
            return result if math.isfinite(result) and 0 <= result <= 1 else None
        except Exception:
            return None
        finally:
            self.lock.release()

router = Router()


class SemanticEncoder:
    """Server-side MiniLM, loaded once. No truncation of unseen instructions."""
    def __init__(self):
        self.model=self.tokenizer=None
        self.revision=None
        self.lock=threading.BoundedSemaphore(1)
    def load(self):
        import json
        path=os.getenv('MATCH_EMBEDDING_MODEL_DIR')
        if not path:return
        try:
            from transformers import AutoTokenizer,AutoModel
            self.tokenizer=AutoTokenizer.from_pretrained(path,local_files_only=True,trust_remote_code=False)
            self.model=AutoModel.from_pretrained(path,local_files_only=True,trust_remote_code=False,use_safetensors=True).eval()
            if self.model.config.hidden_size!=384:raise ValueError('Unexpected encoder dimension')
            self.limit=int(json.loads(Path(path,'sentence_bert_config.json').read_text())['max_seq_length'])
            self.revision=Path(path,'AI_RECEIPT_REVISION').read_text().strip()
        except Exception as exc:
            self.model=self.tokenizer=None
            log.warning('Semantic encoder unavailable (%s)',type(exc).__name__)
    def encode(self,value):
        if self.model is None or not self.lock.acquire(blocking=False):return None
        try:
            import torch
            import torch.nn.functional as F
            inputs=self.tokenizer(value,return_tensors='pt',truncation=False,verbose=False)
            if inputs['input_ids'].shape[-1]>self.limit:return None
            with torch.inference_mode():
                hidden=self.model(**inputs).last_hidden_state
                mask=inputs['attention_mask'].unsqueeze(-1).expand(hidden.size()).float()
                pooled=(hidden*mask).sum(1)/mask.sum(1).clamp(min=1e-9)
                v=F.normalize(pooled,p=2,dim=1)[0].tolist()
            return v if len(v)==384 and all(math.isfinite(x) for x in v) else None
        except Exception:return None
        finally:self.lock.release()

semantic_encoder=SemanticEncoder()
