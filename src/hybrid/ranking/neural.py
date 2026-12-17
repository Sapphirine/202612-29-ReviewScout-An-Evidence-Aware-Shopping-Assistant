"""Small pretrained English models. Serving reads local weights only."""
from pathlib import Path
import os
import numpy as np


def product_document(product):
    # No held-out interactions, generated attributes or review labels enter this text.
    title = product.get('title', '')
    text = product.get('product_text', '')
    return (title + '. ' + text)[:2400]


class LocalNeuralModels:
    def __init__(self, root, threads=2):
        self.root = Path(root)
        self.threads = threads
        self.encoder = None
        self.reranker = None

    def _prepare(self):
        os.environ.setdefault('TOKENIZERS_PARALLELISM', 'false')
        import torch
        torch.set_num_threads(self.threads)

    def encode(self, texts, batch_size=32):
        if self.encoder is None:
            self._prepare()
            from sentence_transformers import SentenceTransformer
            self.encoder = SentenceTransformer(str(self.root / 'encoder'), device='cpu',
                                               local_files_only=True, trust_remote_code=False)
            self.encoder.max_seq_length = 256
        return self.encoder.encode(texts, batch_size=batch_size, normalize_embeddings=True,
                                   convert_to_numpy=True, show_progress_bar=False).astype(np.float32)

    def rerank(self, query, documents):
        if self.reranker is None:
            self._prepare()
            import torch
            from sentence_transformers import CrossEncoder
            self.reranker = CrossEncoder(str(self.root / 'reranker'), device='cpu',
                                         local_files_only=True, trust_remote_code=False,
                                         max_length=384, activation_fn=torch.nn.Identity())
        # Raw logits; they are ranking signals and are not calibrated probabilities.
        return np.asarray(self.reranker.predict([(query, d) for d in documents],
                          batch_size=16, show_progress_bar=False), dtype=float).reshape(-1)
