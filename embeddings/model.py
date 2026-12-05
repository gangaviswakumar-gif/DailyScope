
from sentence_transformers import SentenceTransformer

MODEL_NAME = "BAAI/bge-small-en-v1.5"

print("Loading embedding model...")

model = SentenceTransformer(
    MODEL_NAME,
    device="cpu"
)


def generate_embeddings(texts):
    embeddings = model.encode(
        texts,
        normalize_embeddings=True,
        batch_size=16
    )

    return embeddings


def generate_embedding(text):
    return generate_embeddings([text])[0]
