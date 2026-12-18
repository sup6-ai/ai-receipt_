"""Optional one-time model download. Inference runs on the laptop thereafter."""
from client import HOME
from sentence_transformers import SentenceTransformer
HOME.mkdir(parents=True,exist_ok=True)
model=SentenceTransformer('sentence-transformers/all-MiniLM-L6-v2');model.save(str(HOME/'embedding-model'))
print('Saved local embedding model. Enable semantic embeddings in AI Receipt.')
