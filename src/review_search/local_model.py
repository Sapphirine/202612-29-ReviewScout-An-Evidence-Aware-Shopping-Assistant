"""Run B2's local MiniLM weights with Transformers and the packaged pooling settings."""
from functools import cached_property

import numpy as np


class MiniLM:
    def __init__(self, root, threads):
        import torch
        self.root = root
        self.torch = torch
        torch.set_num_threads(threads)
        self.device = 'cuda' if torch.cuda.is_available() else 'cpu'

    @cached_property
    def encoder(self):
        from transformers import AutoModel, AutoTokenizer
        path = self.root / 'encoder'
        return (AutoTokenizer.from_pretrained(path, local_files_only=True),
                AutoModel.from_pretrained(path, local_files_only=True).eval().to(self.device))

    @cached_property
    def cross_encoder(self):
        from transformers import AutoModelForSequenceClassification, AutoTokenizer
        path = self.root / 'reranker'
        return (AutoTokenizer.from_pretrained(path, local_files_only=True),
                AutoModelForSequenceClassification.from_pretrained(
                    path, local_files_only=True).eval().to(self.device))

    def encode(self, texts, batch_size=32):
        tokenizer, model = self.encoder
        outputs = []
        with self.torch.inference_mode():
            for start in range(0, len(texts), batch_size):
                batch = tokenizer(texts[start:start + batch_size], padding=True,
                                  truncation=True, max_length=256, return_tensors='pt').to(self.device)
                hidden = model(**batch).last_hidden_state
                mask = batch.attention_mask.unsqueeze(-1)
                pooled = (hidden * mask).sum(1) / mask.sum(1).clamp(min=1)
                outputs.append(self.torch.nn.functional.normalize(pooled).cpu().numpy())
        return np.concatenate(outputs)

    def rerank(self, query, documents):
        tokenizer, model = self.cross_encoder
        scores = []
        with self.torch.inference_mode():
            for start in range(0, len(documents), 16):
                batch = documents[start:start + 16]
                inputs = tokenizer([query] * len(batch), batch, padding=True, truncation=True,
                                   max_length=384, return_tensors='pt').to(self.device)
                scores.append(model(**inputs).logits.reshape(-1).cpu().numpy())
        return np.concatenate(scores)
