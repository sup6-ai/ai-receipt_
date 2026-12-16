# ==============================================================================
# File: integration/download_embeddings.py
# Role in project: Optional one-time local embedding model downloader.
# Responsibilities:
#   1. Create the local AIReceipt data directory (`HOME`) if it does not exist.
#   2. Download the `sentence-transformers/all-MiniLM-L6-v2` model once and
#      persist it under `<HOME>/embedding-model` so future semantic embedding
#      inference in `features.py` runs 100% offline on the user's laptop.
# ==============================================================================
"""Optional one-time model download. Inference runs on the laptop thereafter."""
# Import `HOME` (the per-user AIReceipt local data folder) from `client.py`.
from client import HOME
# Import `SentenceTransformer` to fetch and save the local sentence-embedding model.
from sentence_transformers import SentenceTransformer
# Ensure the local AIReceipt data directory exists before saving model weights into it.
HOME.mkdir(parents=True,exist_ok=True)
# Download `all-MiniLM-L6-v2` and save its weights/tokenizer locally under `<HOME>/embedding-model` for offline use.
model=SentenceTransformer('sentence-transformers/all-MiniLM-L6-v2');model.save(str(HOME/'embedding-model'))
# Inform the user in the terminal that the offline embedding model is ready to enable in AI Receipt.
print('Saved local embedding model. Enable semantic embeddings in AI Receipt.')
