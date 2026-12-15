# Teste sem GPU (etapa 1): com só os arquivos escolhidos pelo worker (sem pesos), o diffusers de verdade monta o
# LTX2ImageToVideoPipeline e o LTX2Pipeline com prompt_enhancer=None, pedindo só os componentes que baixamos.
import os, sys, json, importlib.util
from huggingface_hub import HfApi, hf_hub_download
sys.path.insert(0, "ltx")
spec = importlib.util.spec_from_file_location("sel", "ltx/servidor_gpu.py")
src = open("ltx/servidor_gpu.py").read()
ini = src.index("LTX_PASTAS_SEM_USO =")
fim = src.index("def pasta_gb(")
ns = {"os": os, "MODELO": "/tmp/ltx"}
exec(src[ini:src.index("INTERVALO_SINAL_S")] , ns)
exec(src[src.index("def escolher_pesos("):fim], ns)
tok = os.environ.get("HF_TOKEN") or None
repo, pasta = "Lightricks/LTX-2.5-Diffusers", "/tmp/ltx"
arquivos = HfApi(token=tok).list_repo_files(repo)
indices = {}
for a in arquivos:
    if a.endswith(".index.json") and a.split("/")[0] not in ns["LTX_PASTAS_SEM_USO"]:
        with open(hf_hub_download(repo, a, local_dir=pasta, token=tok)) as f:
            indices[a.rpartition("/")[0]] = set(json.load(f)["weight_map"].values())
escolha = ns["escolher_pesos"](arquivos, indices, ns["LTX_PASTAS_SEM_USO"])
pesos = [a for a in escolha if a.endswith(ns["EXT_PESO"])]
for a in escolha:
    if a not in pesos:
        hf_hub_download(repo, a, local_dir=pasta, token=tok)
print("pesos que o worker baixaria:", len(pesos))
import torch, diffusers
from diffusers.pipelines import pipeline_loading_utils as plu, pipeline_utils as pu
pedidos = []
def falso(**kw):
    nome = kw.get("name")
    pedidos.append(nome)
    pasta_comp = os.path.join(kw.get("cached_folder", pasta), nome)
    assert os.path.isdir(pasta_comp), f"componente {nome} pedido mas a pasta não foi baixada"
    return None
pu.load_sub_model = falso
plu.load_sub_model = falso
from diffusers import LTX2ImageToVideoPipeline, LTX2Pipeline
erros = 0
for cls in (LTX2ImageToVideoPipeline, LTX2Pipeline):
    pedidos.clear()
    try:
        cls.from_pretrained(pasta, dtype=torch.bfloat16, prompt_enhancer=None)
    except Exception as e:
        # a montagem final falha com componentes None (é só simulação); o que importa é o que foi pedido
        print(f"{cls.__name__}: parou em {type(e).__name__}: {str(e)[:200]}")
    print(cls.__name__, "pediu:", sorted(pedidos))
    if "prompt_enhancer" in pedidos:
        print("FALHA: pediu prompt_enhancer"); erros += 1
    for comp in ("transformer", "text_encoder", "connectors", "vae", "audio_vae", "vocoder"):
        if comp not in pedidos:
            print("FALHA: não pediu", comp); erros += 1
    # cada componente com pesos pedidos tem as partes do índice presentes na escolha
    for comp in pedidos:
        if comp in indices:
            faltam = [p for p in indices[comp] if f"{comp}/{p}" not in escolha]
            if faltam: print("FALHA: faltam partes", comp, faltam); erros += 1
print("diffusers", diffusers.__version__, "| RESULTADO:", "OK" if not erros else f"{erros} falha(s)")
sys.exit(1 if erros else 0)
