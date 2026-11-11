"""Local ruri embedding model (mean pooling), used only by the embedding server.

Keeping torch/transformers in a dedicated process is deliberate: the Web
server and the CLI must not pay for model weights or GPU memory. This module
is imported only by ``obsidian_ai_hub.embedding.server``.
"""

from __future__ import annotations

import logging

logger = logging.getLogger(__name__)

MAX_LENGTH = 512


class LocalEmbeddingModel:
    """Mean-pooled, unnormalized sentence embeddings from a HF BERT model.

    Normalization is the client's job (see ``utils.http_embedding``), so the
    same vectors can serve both the Vault (L2) and retrieval (cosine) indexes.
    """

    def __init__(
        self,
        model_name: str,
        *,
        device: str = "mps",
        local_files_only: bool = True,
        batch_size: int = 16,
    ) -> None:
        import torch
        from transformers import AutoModel, AutoTokenizer

        device = (device or "cpu").strip().lower()
        if device == "mps" and not torch.backends.mps.is_available():
            # No silent CPU fallback: results are the same but the service
            # would silently run many times slower.
            raise RuntimeError("embedding server device 'mps' is not available")
        if device == "cuda" and not torch.cuda.is_available():
            raise RuntimeError("embedding server device 'cuda' is not available")
        if device not in ("mps", "cuda", "cpu"):
            raise RuntimeError(f"unsupported embedding server device: {device}")

        self._torch = torch
        self.device = device
        self.batch_size = max(1, int(batch_size))
        self.model_name = str(model_name)
        self.tokenizer = AutoTokenizer.from_pretrained(
            self.model_name, local_files_only=local_files_only
        )
        dtype = torch.float32 if device == "cpu" else torch.float16
        model = AutoModel.from_pretrained(
            self.model_name, local_files_only=local_files_only, dtype=dtype
        )
        self.model = model.to(device).eval()
        self.dimension = int(model.config.hidden_size)

    def encode(self, texts: list[str]) -> list[list[float]]:
        """Return one vector per text (mean pooling over non-padding tokens)."""
        if not texts:
            return []
        torch = self._torch
        vectors: list[list[float]] = []
        for start in range(0, len(texts), self.batch_size):
            batch = texts[start : start + self.batch_size]
            encoded = self.tokenizer(
                batch,
                padding=True,
                truncation=True,
                max_length=MAX_LENGTH,
                return_tensors="pt",
            )
            encoded = {key: value.to(self.device) for key, value in encoded.items()}
            with torch.inference_mode():
                output = self.model(**encoded)
            hidden = output.last_hidden_state.float()
            mask = encoded["attention_mask"].float().unsqueeze(-1)
            pooled = (hidden * mask).sum(1) / mask.sum(1).clamp(min=1e-9)
            vectors.extend(pooled.cpu().tolist())
        return vectors
