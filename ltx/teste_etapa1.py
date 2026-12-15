# Testes sem GPU e sem gasto da etapa 1 (baixar menos e carregar só o que a fila pede).
# Rodar: python ltx/teste_etapa1.py   (simula torch, diffusers, huggingface_hub e a API da fábrica)
import json, os, sys, tempfile, threading, time, types

AQUI = os.path.dirname(os.path.abspath(__file__))
TAM = json.load(open(os.path.join(AQUI, "ltx25_arquivos.json")))  # listagem real do repositório em 14/12 (GB)
INDICES = {  # partes citadas nos *.index.json (lidos em 14/12 pelo workflow hf-listar)
    "connectors": {f"diffusion_pytorch_model-0000{i}-of-00002.safetensors" for i in (1, 2)},
    "text_encoder": {f"model-0000{i}-of-00005.safetensors" for i in range(1, 6)},
    "transformer": {f"diffusion_pytorch_model-0000{i}-of-00004.safetensors" for i in range(1, 5)},
}

# ---------- simulações ----------
chamadas = {"download": [], "carregou": [], "api": [], "progresso": []}
fila = []


class Cuda:
    OutOfMemoryError = MemoryError

    @staticmethod
    def get_device_properties(_):
        return types.SimpleNamespace(total_memory=48 * 2**30)

    @staticmethod
    def get_device_name(_):
        return "NVIDIA L40S (simulada)"

    @staticmethod
    def empty_cache():
        pass

    @staticmethod
    def is_available():
        return True


torch = types.ModuleType("torch")
torch.cuda = Cuda
torch.bfloat16, torch.float8_e4m3fn = "bf16", "fp8"
torch.OutOfMemoryError = MemoryError
sys.modules["torch"] = torch


class PipeFalso:
    def __init__(self, nome, kw):
        self.nome, self.kw = nome, kw
        self.transformer = types.SimpleNamespace(enable_layerwise_casting=lambda **k: None)
        self.vae = types.SimpleNamespace(enable_tiling=lambda: None)

    @classmethod
    def criar(cls, nome):
        def from_pretrained(caminho, **kw):
            chamadas["carregou"].append((nome, caminho, kw))
            return cls(nome, kw)
        return types.SimpleNamespace(from_pretrained=from_pretrained)

    def enable_model_cpu_offload(self):
        pass

    def to(self, _):
        return self


diffusers = types.ModuleType("diffusers")
diffusers.LTX2ImageToVideoPipeline = PipeFalso.criar("ltx-i2v")
diffusers.LTX2Pipeline = PipeFalso.criar("ltx-t2v")
diffusers.QwenImageEditPlusPipeline = PipeFalso.criar("qwen")
sys.modules["diffusers"] = diffusers

hf = types.ModuleType("huggingface_hub")


class HfApi:
    def __init__(self, token=None):
        pass

    def list_repo_files(self, repo):
        return list(TAM)


def hf_hub_download(repo, arquivo, local_dir, token=None):
    caminho = os.path.join(local_dir, arquivo)
    os.makedirs(os.path.dirname(caminho), exist_ok=True)
    pasta = arquivo.rpartition("/")[0]
    json.dump({"weight_map": {f"w{i}": p for i, p in enumerate(sorted(INDICES.get(pasta, [])))}}, open(caminho, "w"))
    return caminho


def snapshot_download(repo, local_dir, token=None, allow_patterns=None, ignore_patterns=None):
    time.sleep(0.25)  # "download" demorado: dá tempo de o sinal de progresso disparar
    chamadas["download"].append({"repo": repo, "allow": allow_patterns, "ignore": ignore_patterns})
    os.makedirs(local_dir, exist_ok=True)


hf.HfApi, hf.hf_hub_download, hf.snapshot_download = HfApi, hf_hub_download, snapshot_download
sys.modules["huggingface_hub"] = hf

tmp = tempfile.mkdtemp()
os.environ.update(FABRICA_URL="http://fabrica.teste", FABRICA_WORKER_TOKEN="x", LTX_DIR=os.path.join(tmp, "ltx"),
                  GPU_OCIOSA_MIN="0.002")
sys.path.insert(0, AQUI)
import servidor_gpu as S  # noqa: E402

S.INTERVALO_SINAL_S = 0.05
S.OCIOSA_MIN = 0  # encerra assim que a fila esvazia


def api_falsa(caminho, corpo, timeout=60):
    chamadas["api"].append((caminho, corpo))
    if caminho == "jobs/pegar":
        for i, j in enumerate(fila):
            if j["tipo"] in corpo["tipos"]:
                return {"job": fila.pop(i)}
        return {}
    if caminho == "jobs/progresso":
        chamadas["progresso"].append(corpo["mensagem"])
    return {}


S.api = api_falsa
S.gerar_clipe = lambda motor, job: (motor.carregar("i2v", job["id"]), (lambda: {"url": "u"}, 1.0))[1]
S.gerar_imagem = lambda motor, job: (motor.carregar("qwen", job["id"]), (lambda: {"url": "u"}, 1.0))[1]


def zerar():
    for v in chamadas.values():
        v.clear()
    import shutil
    shutil.rmtree(tmp, ignore_errors=True)
    os.makedirs(tmp)
    S.ultimo_progresso.pop("baixando", None)


def rodar_sessao(jobs):
    zerar()
    fila[:] = jobs
    t = threading.Thread(target=S.main, daemon=True)
    t.start()
    t.join(20)
    assert not t.is_alive(), "o servidor não encerrou sozinho com a fila vazia"


falhas = []


def confere(cond, msg):
    print(("OK   " if cond else "FALHA") + " " + msg)
    if not cond:
        falhas.append(msg)


# 1) Seleção de pesos com a listagem real
escolha = S.escolher_pesos(list(TAM), INDICES)
gb = sum(TAM[a] for a in escolha)
antes = sum(v for a, v in TAM.items() if not a.startswith("transformer_full/"))
print(f"LTX: {len(escolha)} de {len(TAM)} arquivos, {gb:.1f} GB (antes {antes:.1f} GB)")
confere(all(not a.endswith("-of-00008.safetensors") for a in escolha), "transformer em 8 partes fica de fora")
confere(sum(a.startswith("transformer/") and a.endswith("-of-00004.safetensors") for a in escolha) == 4, "transformer em 4 partes (o do índice) entra")
confere("connectors/diffusion_pytorch_model.safetensors" not in escolha, "connectors inteiro (duplicado) fica de fora")
confere(not any(a.split("/")[0] in S.LTX_PASTAS_SEM_USO for a in escolha), "prompt_enhancer, upsamplers, diffusion_decoder e transformer_full ficam de fora")
confere("ltx-2.5-22b-distilled-lora-450-bf16.safetensors" not in escolha, "LoRA da raiz fica de fora")
for pasta in ("text_encoder", "vae", "audio_vae", "vocoder", "tokenizer", "processor", "scheduler", "duration_head"):
    confere(any(a.startswith(pasta + "/") for a in escolha), f"{pasta} entra")
confere("model_index.json" in escolha and "transformer/diffusion_pytorch_model.safetensors.index.json" in escolha, "configs e índices entram")
confere(60 < gb < 75, f"total por ligação ~70 GB (deu {gb:.1f})")

# 2) Sessão só de imagens: não baixa nem carrega o LTX
rodar_sessao([{"id": "img1", "tipo": "imagem_gpu"}, {"id": "img2", "tipo": "imagem_gpu"}])
confere(not any(d["repo"] == S.LTX_REPO for d in chamadas["download"]), "sessão só de imagens não baixa o LTX")
confere([c[0] for c in chamadas["carregou"]] == ["qwen"], "sessão só de imagens carrega só o Qwen, uma vez")
confere(sum(1 for c in chamadas["api"] if c[0] == "jobs/concluir") == 2, "as 2 imagens foram concluídas")

# 3) Sessão só de clipes: nada ao ligar; o 1º clipe baixa só o necessário; o Qwen nunca desce
rodar_sessao([{"id": "c1", "tipo": "clipe"}, {"id": "c2", "tipo": "clipe"}])
primeiro_pegar = next(i for i, c in enumerate(chamadas["api"]) if c[0] == "jobs/pegar")
confere(not any(c[0] == "jobs/progresso" for c in chamadas["api"][:primeiro_pegar]), "nada é baixado ou carregado antes de pegar o 1º job")
d = [x for x in chamadas["download"] if x["repo"] == S.LTX_REPO]
confere(len(d) == 1 and d[0]["allow"] and set(d[0]["allow"]) == set(escolha), "o LTX é baixado uma vez, só com os arquivos escolhidos")
confere(not any(x["repo"] == S.QWEN_REPO for x in chamadas["download"]), "sessão só de clipes não baixa o Qwen")
confere([c[0] for c in chamadas["carregou"]] == ["ltx-i2v"], "o LTX é carregado uma vez para os 2 clipes")
confere(all(c[2].get("prompt_enhancer", "falta") is None for c in chamadas["carregou"]), "LTX carregado com prompt_enhancer=None")
confere(any(m.startswith("gerando na ") and "baixando os pesos do LTX" in m for m in chamadas["progresso"]), "durante o download sai progresso 'gerando na ...' (vigia da fábrica não reabre o job)")
confere(os.path.isfile(os.path.join(os.environ["LTX_DIR"], ".ok")), "marca .ok gravada depois do download")

# 4) Sessão misturada: imagem, depois clipe (troca de modelo sob demanda)
rodar_sessao([{"id": "i1", "tipo": "imagem_gpu"}, {"id": "c1", "tipo": "clipe"}, {"id": "i2", "tipo": "imagem_gpu"}])
seq = [c[0] for c in chamadas["carregou"]]
confere(seq[0] == "qwen" and seq.count("qwen") == 1 and seq[-1] == "ltx-i2v", f"agrupa por modelo: termina as imagens antes do clipe ({seq})")
confere(S.ultimo_progresso.get("baixando") is False, "a marca 'baixando' é desligada no fim do download")

# 5) Se a seleção falhar, baixa como antes
zerar()
HfApi.list_repo_files = lambda self, repo: (_ for _ in ()).throw(RuntimeError("sem rede"))
S.baixar_ltx("x")
confere(chamadas["download"][-1]["ignore"] == ["transformer_full/*"], "falha na seleção → baixa como antes (rede de segurança)")

print("\n" + ("TUDO OK" if not falhas else f"{len(falhas)} FALHA(S)"))
sys.exit(1 if falhas else 0)
