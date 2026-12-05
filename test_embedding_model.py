
from sentence_transformers import SentenceTransformer, util

print("Loading BGE embedding model...")

model = SentenceTransformer(
    "BAAI/bge-small-en-v1.5",
    device="cpu"
)

print("Model loaded successfully!")

articles = [
    "ISRO successfully launches a new lunar exploration mission.",
    "India's space agency sends another spacecraft towards the Moon.",
    "The Indian cricket team wins an international tournament."
]

print("\nGenerating embeddings...")

embeddings = model.encode(
    articles,
    convert_to_tensor=True,
    normalize_embeddings=True,
    batch_size=16
)

print("\n========== RESULTS ==========")

print("Number of articles:", len(articles))
print("Embedding dimensions:", embeddings.shape[1])

similarity_1 = util.cos_sim(
    embeddings[0], embeddings[1]
).item()

similarity_2 = util.cos_sim(
    embeddings[0], embeddings[2]
).item()

print("\nSame-event candidate similarity:", round(similarity_1, 4))
print("Unrelated-event similarity:", round(similarity_2, 4))

print("\nTEST COMPLETED!")
