# Só leitura: lista os arquivos de um repositório do Hugging Face e mostra quais pesos o diffusers usa.
import json, os, sys
from collections import Counter
from huggingface_hub import HfApi, hf_hub_download
repo = sys.argv[1]
tok = os.environ.get("HF_TOKEN") or None
api = HfApi(token=tok)
arqs = list(api.list_repo_tree(repo, recursive=True, expand=True))
total = 0
por_pasta = Counter()
for a in arqs:
    t = getattr(a, "size", None)
    if t:
        total += t
        por_pasta[a.path.split("/")[0] if "/" in a.path else "(raiz)"] += t
        print(f"{t/1e9:8.2f} GB  {a.path}")
print(f"TOTAL {total/1e9:.1f} GB")
for p, t in por_pasta.most_common():
    print(f"PASTA {p}: {t/1e9:.1f} GB")
mi = json.load(open(hf_hub_download(repo, "model_index.json", token=tok)))
print("MODEL_INDEX", json.dumps(mi))
for a in arqs:
    if a.path.endswith(".index.json"):
        idx = json.load(open(hf_hub_download(repo, a.path, token=tok)))
        usados = sorted(set(idx.get("weight_map", {}).values()))
        print(f"INDEX {a.path} -> {usados}")
