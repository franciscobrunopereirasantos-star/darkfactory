# Servidor de clipes e imagens da API de geração: atende a fila de jobs "clipe" (LTX-2.5) e "imagem_gpu" (Qwen),
# baixa e carrega cada modelo só quando um job pede, e encerra depois de GPU_OCIOSA_MIN minutos sem trabalho
# (o servidor_pod.sh desliga a GPU na saída).
import json, math, os, subprocess, sys, threading, time, traceback, urllib.error, urllib.request

import torch

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import receitas_imagem as receitas  # noqa: E402

BASE = os.environ["FABRICA_URL"].rstrip("/")
TOKEN = os.environ["FABRICA_WORKER_TOKEN"]
MODELO = os.environ.get("LTX_DIR", "/workspace/ltx")
QWEN_DIR = os.environ.get("QWEN_DIR", os.path.join(os.path.dirname(MODELO.rstrip("/")), "qwen"))
QWEN_REPO = "Qwen/Qwen-Image-Edit-2509"
LIGHTNING = ("lightx2v/Qwen-Image-Lightning", "Qwen-Image-Edit-2509/Qwen-Image-Edit-2509-Lightning-8steps-V1.0-bf16.safetensors")
LTX_REPO = "Lightricks/LTX-2.5-Diffusers"
# Etapa 1 (14/12): pastas do repositório que o LTX2Pipeline/LTX2ImageToVideoPipeline não carregam. transformer_full só
# serve ao modo "alta" (baixado à parte quando precisa); prompt_enhancer é opcional e carregamos com prompt_enhancer=None
# (o worker nunca liga a melhoria de prompt); upsamplers e diffusion_decoder não entram nesses pipelines.
LTX_PASTAS_SEM_USO = {"transformer_full", "prompt_enhancer", "diffusion_decoder", "latent_upsampler", "temporal_latent_upsampler"}
EXT_PESO = (".safetensors", ".bin", ".pt", ".pth", ".gguf")
# Etapa 2 (bateria 14/12): modelos novos, todos na nossa placa. O worker diz à fábrica o que sabe rodar
# (capacidades); a fábrica só entrega esses jobs (pod antigo nunca pega um job novo).
CAPACIDADES = ["ltx-gpu", "qwen-edit-gpu", "h3-gpu", "h3-image-gpu", "qwen21-gpu", "klein-gpu"]
RAIZ = os.path.dirname(MODELO.rstrip("/")) or "/root/work"
COMFY_VERSAO = "v0.48.0"
WANGP_COMMIT = "55ec6a3"
TORCH_CU126 = "https://download.pytorch.org/whl/cu126"
TORCH_CU128 = "https://download.pytorch.org/whl/cu128"
INTERVALO_SINAL_S = 90  # progresso durante downloads (o vigia da fábrica olha 5 e 15 min)
POD = os.environ.get("RUNPOD_POD_ID", "")
CUSTO_HORA = float(os.environ.get("CUSTO_HORA", "0") or 0)
OCIOSA_MIN = float(os.environ.get("GPU_OCIOSA_MIN", "10"))
INICIO_POD = float(os.environ.get("INICIO_POD", time.time()))
# Trava (F15): se a GPU ficar TRAVADA_MIN minutos sem nenhum progresso, o processo encerra e o pod.sh desliga a GPU
# (para de cobrar). O job fica em 'processando' e a fábrica o reabre e religa a GPU sozinha depois de 15 min.
TRAVADA_MIN = float(os.environ.get("GPU_TRAVADA_MIN", "20"))
ultimo_progresso = {"t": time.time(), "onde": "inicio"}


def marcar(onde):
    ultimo_progresso["t"] = time.time()
    ultimo_progresso["onde"] = onde


def vigia_trava():
    while True:
        time.sleep(30)
        if ultimo_progresso.get("baixando"):  # download de pesos grandes pode passar do limite: não conta como trava
            marcar("baixando pesos")
            continue
        parado = time.time() - ultimo_progresso["t"]
        if parado > TRAVADA_MIN * 60:
            msg = f"GPU travada: {parado / 60:.0f} min sem progresso (em {ultimo_progresso['onde']}); desligando para não cobrar"
            print(f"[servidor] {msg}", flush=True)
            try:
                api("gpu/sinal", {"pod_id": POD, "gpu": estado["gpu"], "estado": "travada", "custo_hora": CUSTO_HORA,
                                  "mensagem": msg, "segundos_desde_ligar": round(time.time() - INICIO_POD)}, timeout=15)
            except Exception:  # noqa
                pass
            os._exit(3)
DESTILADO = dict(guidance_scale=1.0, stg_scale=0.0, modality_scale=1.0, guidance_rescale=0.0,
                 audio_guidance_scale=1.0, audio_stg_scale=0.0, audio_modality_scale=1.0, audio_guidance_rescale=0.0)
estado = {"estado": "ligando", "gpu": ""}


def escolher_pesos(arquivos, indices, sem_uso=LTX_PASTAS_SEM_USO):
    """Regra pura: quais arquivos do repositório baixar. `indices` = {pasta: {partes citadas no *.index.json}}.
    Pula pastas sem uso e pesos soltos na raiz (a LoRA destilada, que o worker não usa). Numa pasta com índice, baixa só
    as partes que o índice cita: o repositório traz o transformer em 4 e em 8 partes (38 GB cada) e o connectors inteiro
    e em 2 partes; o diffusers, quando há índice, carrega só as partes do índice."""
    escolhidos = []
    for a in arquivos:
        pasta, _, nome = a.rpartition("/")
        if a.split("/")[0] in sem_uso and "/" in a:
            continue
        if not a.endswith(EXT_PESO):
            escolhidos.append(a)
        elif pasta and (pasta not in indices or nome in indices[pasta]):
            escolhidos.append(a)
    return escolhidos


def pasta_gb(caminho):
    total = 0
    for raiz, _, nomes in os.walk(caminho):
        for n in nomes:
            try:
                total += os.path.getsize(os.path.join(raiz, n))
            except OSError:
                pass
    return total / 1e9


class SinalDownload:
    """Durante um download grande: marca 'baixando' (a trava local não dispara) e, com job, manda progresso
    'gerando na ...' a cada 90 s. Sem isso o vigia da fábrica (15 min sem 'gerando na' / 5 min sem evento do job)
    reabriria o job e religaria a GPU enquanto os pesos ainda descem."""

    def __init__(self, job_id, rotulo, pasta):
        self.job_id, self.rotulo, self.pasta = job_id, rotulo, pasta
        self.parar = threading.Event()

    def __enter__(self):
        ultimo_progresso["baixando"] = True
        if self.job_id:
            progresso(self.job_id, f"gerando na {estado['gpu']} (baixando {self.rotulo})")
        threading.Thread(target=self._laco, daemon=True).start()
        return self

    def _laco(self):
        while not self.parar.wait(INTERVALO_SINAL_S):
            msg = f"gerando na {estado['gpu']} (baixando {self.rotulo}: {pasta_gb(self.pasta):.0f} GB)"
            if self.job_id:
                progresso(self.job_id, msg)
            else:
                print(f"[servidor] {msg}", flush=True)

    def __exit__(self, *_):
        self.parar.set()
        ultimo_progresso["baixando"] = False
        marcar(f"{self.rotulo} baixado")
        return False


def baixar_ltx(job_id=None):
    """Baixa só os pesos do LTX que o worker usa (~70 GB em vez de ~136 GB), na 1ª vez que um job pede o LTX."""
    if os.path.isfile(os.path.join(MODELO, ".ok")):
        return
    from huggingface_hub import HfApi, hf_hub_download, snapshot_download
    tok = os.environ.get("HF_TOKEN") or None
    t = time.time()
    with SinalDownload(job_id, "os pesos do LTX", MODELO):
        try:
            arquivos = HfApi(token=tok).list_repo_files(LTX_REPO)
            indices = {}
            for a in arquivos:
                if a.endswith(".index.json") and a.split("/")[0] not in LTX_PASTAS_SEM_USO:
                    with open(hf_hub_download(LTX_REPO, a, local_dir=MODELO, token=tok)) as f:
                        indices[a.rpartition("/")[0]] = set(json.load(f).get("weight_map", {}).values())
            escolha = escolher_pesos(arquivos, indices)
            print(f"[servidor] LTX: baixando {len(escolha)} de {len(arquivos)} arquivos", flush=True)
            snapshot_download(LTX_REPO, local_dir=MODELO, token=tok, allow_patterns=escolha)
        except Exception as e:  # noqa
            # rede de segurança: se a seleção falhar, baixa como antes (mais lento, mas funciona)
            print(f"[servidor] seleção de pesos do LTX falhou ({str(e)[:200]}): baixando como antes", flush=True)
            snapshot_download(LTX_REPO, local_dir=MODELO, token=tok, ignore_patterns=["transformer_full/*"])
    open(os.path.join(MODELO, ".ok"), "w").write("ok")
    print(f"[servidor] pesos do LTX prontos em {time.time() - t:.0f} s ({pasta_gb(MODELO):.0f} GB)", flush=True)


def api(caminho, corpo, timeout=60):
    req = urllib.request.Request(f"{BASE}/api/public/fabrica/worker/{caminho}", data=json.dumps(corpo).encode(),
                                 headers={"content-type": "application/json", "authorization": f"Bearer {TOKEN}"}, method="POST")
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read() or b"{}")


def sinal():
    try:
        api("gpu/sinal", {"pod_id": POD, "gpu": estado["gpu"], "estado": estado["estado"], "custo_hora": CUSTO_HORA,
                          "segundos_desde_ligar": round(time.time() - INICIO_POD)}, timeout=20)
    except Exception as e:  # noqa
        print("[servidor] sinal falhou:", e, flush=True)


def batimento():
    while True:
        sinal()
        time.sleep(60)


def progresso(job, msg, dados=None):
    marcar(f"job {job}")
    print(f"[servidor] {job}: {msg}", flush=True)
    try:
        api("jobs/progresso", {"job_id": job, "mensagem": msg[:1900], "dados": dados or {}})
    except Exception as e:  # noqa
        print("[servidor] progresso falhou:", e, flush=True)


def enviar(job, arquivo, nome, tipo="video/mp4"):
    r = api("jobs/upload-url", {"job_id": job, "nome": nome})
    with open(arquivo, "rb") as f:
        urllib.request.urlopen(urllib.request.Request(r["upload_url"], data=f.read(), method="PUT",
                               headers={"content-type": tipo, "x-upsert": "true"}), timeout=300).read()
    return r.get("url_final")


def ajustar_orientacao(img, aspecto):
    """Rede de segurança: se a imagem veio na orientação errada para o vídeo, corta o centro na proporção certa
    (nunca encaixa com faixas). aspecto "9:16" → vertical; "16:9" → horizontal; vazio → mantém."""
    if aspecto not in ("9:16", "16:9"):
        return img
    alvo = 9 / 16 if aspecto == "9:16" else 16 / 9
    w, h = img.size
    atual = w / h
    if (alvo < 1) == (atual < 1) and abs(atual - alvo) / alvo < 0.15:
        return img
    if atual > alvo:  # larga demais: corta as laterais
        nw = max(16, round(h * alvo))
        x = (w - nw) // 2
        caixa = (x, 0, x + nw, h)
    else:  # alta demais: corta em cima e embaixo
        nh = max(16, round(w / alvo))
        y = (h - nh) // 2
        caixa = (0, y, w, y + nh)
    print(f"[gpu] imagem {w}x{h} fora do formato {aspecto}: corte central {caixa}", flush=True)
    return img.crop(caixa)


def tamanho_ltx(w, h):
    if w % 32 == 0 and h % 32 == 0 and w <= 1376:
        return w, h
    s = 1376 / w if w >= h else 1376 / h
    return max(32, int(round(w * s / 32)) * 32), max(32, int(round(h * s / 32)) * 32)


def recortar_proporcao(img, alvo):
    """Corte central na proporção `alvo` (largura/altura), sem esticar e sem faixa."""
    w, h = img.size
    if abs(w / h - alvo) < 1e-3:
        return img
    if w / h > alvo:
        nw = max(16, round(h * alvo))
        x = (w - nw) // 2
        return img.crop((x, 0, x + nw, h))
    nh = max(16, round(w / alvo))
    y = (h - nh) // 2
    return img.crop((0, y, w, y + nh))


def ajustar_tamanho(img, w, h):
    """Corta no centro na proporção pedida e reduz/aumenta para w x h (a imagem entra igual nos dois motores)."""
    from PIL import Image
    img = recortar_proporcao(img, w / h)
    return img if img.size == (w, h) else img.resize((w, h), Image.LANCZOS)


def rodar(cmd, cwd=None, env=None, limite_s=3600):
    """Roda um comando de instalação; na falha, levanta erro com o fim da saída."""
    r = subprocess.run(cmd, cwd=cwd, env=env, capture_output=True, text=True, timeout=limite_s)
    if r.returncode != 0:
        raise RuntimeError(f"{' '.join(map(str, cmd))[:200]} falhou ({r.returncode}): {(r.stdout + r.stderr)[-1200:]}")
    return r.stdout


class MemoriaMax:
    """Pico de memória da placa (nvidia-smi, vale também para os processos do ComfyUI e do WanGP)."""

    def __init__(self):
        self.pico = 0
        threading.Thread(target=self._laco, daemon=True).start()

    def zerar(self):
        self.pico = 0

    def _laco(self):
        while True:
            try:
                usado = subprocess.run(["nvidia-smi", "--query-gpu=memory.used", "--format=csv,noheader,nounits"],
                                       capture_output=True, text=True, timeout=10).stdout.split()
                self.pico = max(self.pico, int(usado[0]) / 1024)
            except Exception:  # noqa
                pass
            time.sleep(3)


memoria = None


def espaco_livre_gb():
    import shutil
    return shutil.disk_usage(RAIZ if os.path.isdir(RAIZ) else "/").free / 1e9


def garantir_espaco(gb, manter=()):
    """Disco do pod é de 200 GB e todos os modelos juntos passam de 260 GB: antes de baixar, apaga os pesos de
    modelos que não estão em uso (eles voltam a ser baixados se outro job pedir)."""
    import glob, shutil
    if espaco_livre_gb() >= gb + 15:
        return
    candidatos = [MODELO, QWEN_DIR, os.path.join(RAIZ, "Wan2GP", "ckpts")]
    candidatos += glob.glob(os.path.join(RAIZ, "ComfyUI", "models", "*", "*.safetensors"))
    manter = [os.path.abspath(m) for m in manter]
    # Só o que existe: um modelo nunca baixado neste pod (ex.: a pasta do Qwen Edit) não tem tamanho.
    candidatos = [c for c in candidatos if os.path.lexists(c)]

    def tamanho(x):
        try:
            return pasta_gb(x) if os.path.isdir(x) else os.path.getsize(x) / 1e9
        except OSError:
            return 0

    for c in sorted(candidatos, key=lambda x: -tamanho(x)):
        if espaco_livre_gb() >= gb + 15:
            break
        if not os.path.exists(c) or any(os.path.abspath(c) == m or os.path.abspath(c).startswith(m + os.sep) for m in manter):
            continue
        print(f"[servidor] disco cheio: apagando {c}", flush=True)
        if os.path.isdir(c):
            shutil.rmtree(c, ignore_errors=True)
        else:
            os.remove(c)
    if espaco_livre_gb() < gb:
        raise RuntimeError(f"sem disco: precisa de {gb:.0f} GB, livre {espaco_livre_gb():.0f} GB")


class Comfy:
    """Imagem (H3-Image, Qwen 2.1, Klein) num ComfyUI v0.48.0 com ambiente próprio, em 127.0.0.1:8188.
    Instalado e ligado só quando chega o 1º job de um desses modelos."""

    URL = "http://127.0.0.1:8188"

    def __init__(self):
        self.dir = os.path.join(RAIZ, "ComfyUI")
        self.venv = os.path.join(RAIZ, "comfy-venv")
        self.proc = None
        self.conferido = False

    def http(self, caminho, corpo=None, bruto=False, espera=60):
        r = urllib.request.Request(self.URL + caminho, data=None if corpo is None else json.dumps(corpo).encode(),
                                   headers={"content-type": "application/json"})
        try:
            b = urllib.request.urlopen(r, timeout=espera).read()
        except urllib.error.HTTPError as erro:
            raise RuntimeError(f"ComfyUI HTTP {erro.code}: {erro.read()[:1500].decode(errors='replace')}")
        return b if bruto else json.loads(b or b"{}")

    def instalar(self, job_id):
        if os.path.isfile(os.path.join(self.venv, ".ok")):
            return 0.0
        t = time.time()
        garantir_espaco(12)
        with SinalDownload(job_id, "o ComfyUI", self.venv):
            if not os.path.isdir(self.dir):
                rodar(["git", "clone", "-q", "--depth", "1", "-b", COMFY_VERSAO, "https://github.com/Comfy-Org/ComfyUI", self.dir])
            rodar([sys.executable, "-m", "venv", self.venv])
            pip = os.path.join(self.venv, "bin", "pip")
            rodar([pip, "install", "-q", "-U", "pip"])
            rodar([pip, "install", "-q", "torch", "torchvision", "--index-url", TORCH_CU126])
            rodar([pip, "install", "-q", "-r", "requirements.txt", "huggingface_hub[hf_transfer]"], cwd=self.dir)
        open(os.path.join(self.venv, ".ok"), "w").write("ok")
        return time.time() - t

    def ligar(self):
        if self.proc is not None and self.proc.poll() is None:
            return
        log = open("/root/comfy.log", "a")
        self.proc = subprocess.Popen([os.path.join(self.venv, "bin", "python"), "main.py", "--listen", "127.0.0.1", "--port", "8188",
                                      "--disable-auto-launch"], cwd=self.dir, stdout=log, stderr=subprocess.STDOUT)
        for _ in range(150):
            try:
                self.http("/system_stats", espera=5)
                break
            except Exception:  # noqa
                if self.proc.poll() is not None:
                    raise RuntimeError("ComfyUI não subiu: " + open("/root/comfy.log").read()[-1500:])
                time.sleep(2)
        else:
            raise RuntimeError("ComfyUI não respondeu em 5 min")
        if not self.conferido:  # antes de baixar pesos: toda receita bate com este ComfyUI?
            grafos = [receitas.receita(m, "x", refs, 1, 768, 1344) for m in receitas.MODELOS for refs in ([], ["a.png", "b.png"])]
            ruins = receitas.conferir_nos(self.http("/object_info", espera=120), grafos)
            if ruins:
                raise RuntimeError("receita não bate com o ComfyUI: " + "; ".join(ruins)[:1500])
            self.conferido = True

    def baixar(self, modelo, job_id):
        from huggingface_hub import hf_hub_download
        import shutil
        faltam = [(r, c, p) for r, c, p in receitas.MODELOS[modelo][1]
                  if not os.path.isfile(os.path.join(self.dir, "models", p, os.path.basename(c)))]
        if not faltam:
            return 0.0
        t = time.time()
        precisa = {"h3-image-gpu": 49, "qwen21-gpu": 17, "klein-gpu": 11}.get(modelo, 50)
        garantir_espaco(precisa, manter=[os.path.join(self.dir, "models", p, os.path.basename(c)) for _, c, p in receitas.MODELOS[modelo][1]])
        tmp = os.path.join(RAIZ, "baixando", modelo)
        with SinalDownload(job_id, f"os pesos do {modelo}", tmp):
            for repo, cam, pasta in faltam:
                dest = os.path.join(self.dir, "models", pasta, os.path.basename(cam))
                os.makedirs(os.path.dirname(dest), exist_ok=True)
                shutil.move(hf_hub_download(repo, cam, local_dir=tmp, token=os.environ.get("HF_TOKEN") or None), dest)
        shutil.rmtree(tmp, ignore_errors=True)
        return time.time() - t

    def liberar(self):
        if self.proc is not None and self.proc.poll() is None:
            try:
                self.http("/free", {"unload_models": True, "free_memory": True})
                time.sleep(3)
            except Exception as erro:  # noqa
                print("[servidor] ComfyUI /free falhou:", erro, flush=True)

    def gerar_imagem(self, motor, job, modelo):
        from PIL import Image
        import io, urllib.parse
        e = job.get("entrada") or {}
        tempos = {}
        largura = max(256, int(e.get("largura") or 768) // 16 * 16)
        altura = max(256, int(e.get("altura") or 1344) // 16 * 16)
        if e.get("aspecto") == "9:16" and largura > altura or e.get("aspecto") == "16:9" and largura < altura:
            largura, altura = altura, largura
        seed = int(e.get("seed") or 42)
        texto = str(e.get("prompt_exato") or e.get("prompt") or "").strip()
        tempos["instalar_s"] = round(self.instalar(job["id"]), 1)
        motor.preparar(f"comfy:{modelo}")
        t = time.time()
        self.ligar()
        tempos["ligar_comfy_s"] = round(time.time() - t, 1)
        tempos["baixar_s"] = round(self.baixar(modelo, job["id"]), 1)
        refs = []
        for i, u in enumerate(e.get("referencias_url") or [], 1):
            nome = f"ref-{job['id']}-{i}.png"
            baixar_imagem(u).save(os.path.join(self.dir, "input", nome))
            refs.append(nome)
        grafo = receitas.receita(modelo, texto, refs, seed, largura, altura, prefixo=job["id"])
        primeira = motor.tipo != f"comfy:{modelo}"
        progresso(job["id"], f"gerando na {estado['gpu']} ({modelo}{', carregando o modelo' if primeira else ''})")
        t1 = time.time()
        pid = self.http("/prompt", {"prompt": grafo})["prompt_id"]
        arq = None
        while time.time() - t1 < 900:
            h = self.http(f"/history/{pid}").get(pid)
            if h and h.get("status", {}).get("status_str") == "error":
                raise RuntimeError("ComfyUI: " + str([x[1].get("exception_message") for x in h["status"]["messages"]
                                                       if x[0] == "execution_error"])[:1200])
            ims = [i for saida in (h or {}).get("outputs", {}).values() for i in saida.get("images", [])]
            if ims:
                arq = self.http("/view?" + urllib.parse.urlencode({k: ims[0][k] for k in ("filename", "subfolder", "type")}), bruto=True)
                break
            marcar(f"job {job['id']} gerando")
            time.sleep(0.5)
        if arq is None:
            self.http("/interrupt", {})
            raise RuntimeError("ComfyUI passou de 15 minutos")
        gpu_s = time.time() - t1
        pico_gb = round(memoria.pico, 1) if memoria else None  # lido agora: o próximo job zera o contador
        motor.tipo = f"comfy:{modelo}"
        tempos["gerar_s" if not primeira else "carregar_e_gerar_s"] = round(gpu_s, 1)
        bruta = Image.open(io.BytesIO(arq)).convert("RGB")
        img = ajustar_tamanho(bruta, largura, altura)
        for r in refs:
            try:
                os.remove(os.path.join(self.dir, "input", r))
            except OSError:
                pass
        nome = receitas.MODELOS[modelo][0]

        def finalizar():
            caminho = f"/root/imagem-{job['id']}.png"
            img.save(caminho)
            url = enviar(job["id"], caminho, "imagem.png", "image/png")
            os.remove(caminho)
            return {"url": url, "largura": img.width, "altura": img.height, "modelo": modelo, "passos": receitas.PASSOS[nome],
                    "seed": seed, "tamanho_gerado": list(bruta.size), "prompt_enviado": texto, "tempos": tempos,
                    "memoria_max_gb": pico_gb, "comfyui": COMFY_VERSAO}

        return finalizar, gpu_s


class H3Video:
    """MiniMax H3 (vídeo) no WanGP (commit fixo), em ambiente e processo próprios (h3_servico.py).
    Instalado, baixado e carregado só quando chega o 1º clipe h3-gpu; encerrado ao trocar de modelo."""

    def __init__(self):
        self.dir = os.path.join(RAIZ, "Wan2GP")
        self.venv = os.path.join(RAIZ, "wangp-venv")
        self.proc = None
        self.respostas = None

    def instalar(self, job_id):
        if os.path.isfile(os.path.join(self.venv, ".ok")):
            return 0.0
        t = time.time()
        garantir_espaco(15)
        with SinalDownload(job_id, "o WanGP", self.venv):
            if not os.path.isdir(self.dir):
                rodar(["git", "clone", "-q", "https://github.com/deepbeepmeep/Wan2GP.git", self.dir])
            rodar(["git", "checkout", "-q", WANGP_COMMIT], cwd=self.dir)
            rodar([sys.executable, "-m", "venv", self.venv])
            pip = os.path.join(self.venv, "bin", "pip")
            rodar([pip, "install", "-q", "-U", "pip"])
            # PyTorch 2.10 (versão da instalação do WanGP), build CUDA 12.8; depois os requisitos do WanGP.
            # Prova de 14/12: torchaudio 2.7.1 ficou com torch mais novo trazido pelos requisitos e o H3 não abriu
            # (_torchaudio_sox.so). Por isso, no fim, torch, torchvision e torchaudio são alinhados na mesma versão.
            rodar([pip, "install", "-q", "torch==2.10.0", "torchvision==0.25.0", "torchaudio==2.10.0", "--index-url", TORCH_CU128])
            # trava torch/torchvision/torchaudio nessa versão enquanto instala os requisitos (sem a trava, algum
            # requisito puxava o torch mais novo do PyPI e o torchaudio ficava incompatível)
            trava = os.path.join(self.venv, "trava-torch.txt")
            open(trava, "w").write("torch==2.10.0+cu128\ntorchvision==0.25.0+cu128\ntorchaudio==2.10.0+cu128\n")
            rodar([pip, "install", "-q", "--ignore-installed", "PyJWT", "-r", "requirements.txt", "-c", trava,
                   "--extra-index-url", TORCH_CU128], cwd=self.dir)
            py = os.path.join(self.venv, "bin", "python")
            rodar([py, "-c", "import torch, torchaudio, torchvision, torchaudio.functional; print(torch.__version__, torchaudio.__version__)"])
        open(os.path.join(self.venv, ".ok"), "w").write("ok")
        return time.time() - t

    def ligar(self):
        import queue
        if self.proc is not None and self.proc.poll() is None:
            return
        servico = os.path.join(os.path.dirname(os.path.abspath(__file__)), "h3_servico.py")
        env = dict(os.environ, WANGP_DIR=self.dir, H3_SAIDA=os.path.join(RAIZ, "h3_saida"))
        self.proc = subprocess.Popen([os.path.join(self.venv, "bin", "python"), "-u", servico], cwd=self.dir, env=env,
                                     stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, bufsize=1)
        self.respostas = queue.Queue()
        log = open("/root/h3.log", "a")

        def ler():
            for linha in self.proc.stdout:
                if linha.startswith("##H3 "):
                    self.respostas.put(json.loads(linha[5:]))
                else:
                    log.write(linha)
                    log.flush()
            self.respostas.put({"ok": False, "erro": "processo do H3 terminou: " + open("/root/h3.log").read()[-1200:]})
        threading.Thread(target=ler, daemon=True).start()
        r = self.respostas.get(timeout=900)
        if not r.get("pronto"):
            raise RuntimeError(r.get("erro") or "WanGP não iniciou")

    def parar(self):
        if self.proc is not None and self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(30)
            except subprocess.TimeoutExpired:
                self.proc.kill()
        self.proc = None
        torch.cuda.empty_cache()

    def gerar_clipe(self, motor, job):
        import imageio_ffmpeg
        e = job.get("entrada") or {}
        tempos = {}
        dur = int(max(5, min(15, math.ceil(float(e.get("duracao_s") or 5)))))
        seed = int(e.get("seed") or 1000)
        prompt = str(e.get("prompt_exato") or "").strip() or prompt_h3(e)
        vertical = e.get("aspecto", "9:16") != "16:9"
        w, h = (720, 1280) if vertical else (1280, 720)
        tempos["instalar_s"] = round(self.instalar(job["id"]), 1)
        motor.preparar("h3")
        t = time.time()
        self.ligar()
        tempos["ligar_wangp_s"] = round(time.time() - t, 1)
        imagem = f"/root/h3-inicio-{job['id']}.png"
        ajustar_tamanho(baixar_imagem(e["imagem_url"]), w, h).save(imagem)
        primeira = motor.tipo != "h3"
        ckpts = os.path.join(self.dir, "ckpts")
        if primeira and pasta_gb(ckpts) < 40:
            garantir_espaco(50, manter=[ckpts, self.dir, self.venv])
        progresso(job["id"], f"gerando na {estado['gpu']} (h3-gpu{', baixando/carregando o modelo' if primeira else ''})")
        t1 = time.time()
        pedido = {"prompt": prompt, "imagem": imagem, "seed": seed, "resolucao": f"{w}x{h}", "duracao_s": dur}
        with (SinalDownload(job["id"], "os pesos do H3", ckpts) if primeira else _Nada()):
            r = self._pedir(job, pedido)
        if not r.get("ok"):
            raise RuntimeError(r.get("erro") or "H3 falhou")
        motor.tipo = "h3"
        tempos["carregar_e_gerar_s" if primeira else "gerar_s"] = round(time.time() - t1, 1)
        tempos["ate_passo1_s"] = r.get("ate_passo1_s")
        bruto = r["arquivo"]
        # Bateria 14/12: o H3 trocou e inventou palavras na fala ("madandro", "É.", "Haha!"). Clipe com fala é conferido
        # pelo Whisper na própria placa; palavra trocada, inventada ou faltando vira 1 refazer (semente + 1), como o plano B.
        fala = None
        fala_texto = str(e.get("fala_texto") or "").strip()
        if fala_texto and e.get("conferir_fala", True) is not False:
            t2 = time.time()
            ouvido = self._transcrever(job, bruto)
            fala = {"pedido": fala_texto, "ouvido": ouvido, "diferencas": comparar_fala(fala_texto, ouvido) if ouvido is not None else None,
                    "conferida": None if ouvido is None else not comparar_fala(fala_texto, ouvido), "refeito": False, "seed_original": seed}
            if fala["conferida"] is False:
                progresso(job["id"], f"fala diferente do texto ({'; '.join(fala['diferencas'])[:300]}): refazendo 1 vez com semente {seed + 1}",
                          {"fala": fala}, )
                r2 = self._pedir(job, dict(pedido, seed=seed + 1))
                if r2.get("ok"):
                    ouvido2 = self._transcrever(job, r2["arquivo"])
                    dif2 = comparar_fala(fala_texto, ouvido2) if ouvido2 is not None else None
                    melhor = dif2 is not None and len(dif2) < len(fala["diferencas"])
                    fala["refeito"] = True
                    fala["tentativa_2"] = {"seed": seed + 1, "ouvido": ouvido2, "diferencas": dif2}
                    if melhor:
                        try:
                            os.remove(bruto)
                        except OSError:
                            pass
                        bruto, seed, r = r2["arquivo"], seed + 1, r2
                        fala.update(ouvido=ouvido2, diferencas=dif2, conferida=not dif2)
                    else:
                        try:
                            os.remove(r2["arquivo"])
                        except OSError:
                            pass
                else:
                    fala["refeito"] = True
                    fala["tentativa_2"] = {"seed": seed + 1, "erro": str(r2.get("erro"))[:500]}
                fala["usada_seed"] = seed
            tempos["conferir_fala_s"] = round(time.time() - t2, 1)
        gpu_s = time.time() - t1
        pico_gb = round(memoria.pico, 1) if memoria else None

        def finalizar():
            final = f"/root/clipe-{job['id']}.mp4"
            subprocess.run([imageio_ffmpeg.get_ffmpeg_exe(), "-y", "-loglevel", "error", "-i", bruto,
                            "-vf", f"scale={w}:{h}:flags=lanczos,setsar=1", "-r", "24", "-t", str(dur),
                            "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-ac", "2", "-c:v", "libx264", "-crf", "16",
                            "-preset", "medium", "-pix_fmt", "yuv420p", "-movflags", "+faststart", final], check=True)
            url = enviar(job["id"], final, "clipe.mp4")
            for f in (bruto, final, imagem):
                try:
                    os.remove(f)
                except OSError:
                    pass
            return {"url": url, "duracao_s": float(dur), "largura": w, "altura": h, "modelo": r.get("modelo"), "motor": "h3-gpu",
                    "passos": r.get("passos"), "seed": seed, "resolucao": f"{w}x{h}", "prompt_enviado": prompt, "tem_audio": True,
                    "tempos": tempos, "memoria_max_gb": pico_gb, "wangp": WANGP_COMMIT, **({"fala": fala} if fala else {})}

        return finalizar, gpu_s

    def _pedir(self, job, pedido):
        """Manda um pedido ao h3_servico.py e espera a resposta final (repassa o progresso)."""
        self.proc.stdin.write(json.dumps(pedido, ensure_ascii=False) + "\n")
        self.proc.stdin.flush()
        while True:
            r = self.respostas.get(timeout=1800)
            if "progresso" in r:
                progresso(job["id"], f"gerando na {estado['gpu']} (h3-gpu, {r['progresso']})")
                continue
            return r

    def _transcrever(self, job, video):
        """Texto falado no clipe, ou None se não deu para transcrever (a falha da conferência não derruba o clipe)."""
        import imageio_ffmpeg
        wav = f"/root/fala-h3-{job['id']}.wav"
        try:
            subprocess.run([imageio_ffmpeg.get_ffmpeg_exe(), "-y", "-loglevel", "error", "-i", video, "-vn", "-ac", "1",
                            "-ar", "16000", "-c:a", "pcm_s16le", wav], check=True)
            r = self._pedir(job, {"cmd": "transcrever", "wav": wav})
            if not r.get("ok"):
                progresso(job["id"], f"conferência de fala indisponível: {str(r.get('erro'))[:300]}")
                return None
            return r.get("texto") or ""
        except Exception as ex:  # noqa
            progresso(job["id"], f"conferência de fala indisponível: {type(ex).__name__}: {str(ex)[:300]}")
            return None
        finally:
            try:
                os.remove(wav)
            except OSError:
                pass


class _Nada:
    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False


def palavras_fala(texto):
    """Palavras de uma fala para comparar: minúsculas, sem acento e sem pontuação."""
    import unicodedata
    t = unicodedata.normalize("NFKD", str(texto or "").lower())
    t = "".join(c for c in t if not unicodedata.combining(c))
    t = "".join(c if c.isalnum() else " " for c in t)
    return t.split()


def comparar_fala(pedido, ouvido):
    """Diferenças entre a fala pedida e a transcrita: palavra trocada, inventada ou faltando. Lista vazia = igual."""
    import difflib
    a, b = palavras_fala(pedido), palavras_fala(ouvido)
    dif = []
    for op, i1, i2, j1, j2 in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        if op == "replace":
            dif.append(f"trocou \"{' '.join(a[i1:i2])}\" por \"{' '.join(b[j1:j2])}\"")
        elif op == "insert":
            dif.append(f"inventou \"{' '.join(b[j1:j2])}\"")
        elif op == "delete":
            dif.append(f"faltou \"{' '.join(a[i1:i2])}\"")
    return dif


def prompt_h3(e):
    """Igual ao promptH3 da fábrica (src/fabrica/geracao/prompt-h3.ts), para clipe h3-gpu sem prompt_exato."""
    fala = str(e.get("fala_texto") or "").strip()
    voz = str(e.get("voz_descricao") or "").strip() or "natural voice"
    cena = " ".join(x for x in [
        f"[Shot 1] {str(e.get('prompt_movimento') or '').strip()}",
        f"The speaker says (S1) <d>[Portuguese] {fala}</d> The speech completes naturally within the shot with precise lip synchronization." if fala else "",
        "The camera holds still, one single continuous take.",
    ] if x)
    som = (f"clear synchronized close voice of the speaker (S1): Brazilian Portuguese, São Paulo accent, {voz}." if fala
           else "ambient sound only.")
    return f"integrated_multimodal_description: {cena}\noverall_soundscape: {som}\nnon_diegetic_music: None."


class Motor:
    """Mantém um pipeline carregado (LTX image-to-video, text-to-video ou Qwen de imagem) e troca quando precisa."""

    def __init__(self):
        self.pipe, self.tipo, self.modo, self.lightning = None, None, "bf16", False
        self.vram = torch.cuda.get_device_properties(0).total_memory / 2**30
        self.comfy, self.h3 = Comfy(), H3Video()

    def preparar(self, alvo):
        """Um modelo na memória por vez: antes de usar `alvo` (i2v/t2v/qwen/comfy:<modelo>/h3), solta o que estiver
        carregado em outro lugar (pipeline do diffusers, modelos do ComfyUI ou o processo do WanGP)."""
        if alvo == self.tipo:
            return
        if self.pipe is not None and (alvo.startswith("comfy:") or alvo == "h3"):
            del self.pipe
            self.pipe = None
            torch.cuda.empty_cache()
        if (self.tipo or "").startswith("comfy:"):
            self.comfy.liberar()
        if self.tipo == "h3" and alvo != "h3":
            self.h3.parar()
        if alvo.startswith("comfy:") or alvo == "h3":
            self.tipo = None if alvo != self.tipo else self.tipo

    def carregar(self, tipo, job_id=None):
        if self.tipo == tipo:
            return
        self.preparar(tipo)
        if self.pipe is not None:
            del self.pipe
            self.pipe, self.tipo = None, None
            torch.cuda.empty_cache()
        if tipo == "qwen":
            return self.carregar_qwen(job_id)
        baixar_ltx(job_id)
        from diffusers import LTX2ImageToVideoPipeline, LTX2Pipeline
        cls = LTX2ImageToVideoPipeline if tipo.startswith("i2v") else LTX2Pipeline
        # prompt_enhancer=None: componente opcional que o worker não usa (não é baixado; 10 GB a menos na memória)
        try:
            self.pipe = cls.from_pretrained(MODELO, dtype=torch.bfloat16, prompt_enhancer=None)
        except TypeError:
            self.pipe = cls.from_pretrained(MODELO, torch_dtype=torch.bfloat16, prompt_enhancer=None)
        self.modo = "bf16"
        if tipo.endswith("_alta"):
            # Qualidade alta: troca o transformer destilado (padrão do repositório) pelo completo (transformer_full),
            # que é o feito para 40 passos com guidance. Baixa na 1ª vez (não vem no download padrão do pod).
            completo = os.path.join(MODELO, "transformer_full")
            if not os.path.isfile(os.path.join(completo, ".ok")):
                from huggingface_hub import snapshot_download
                t = time.time()
                with SinalDownload(job_id, "o transformer completo do LTX", completo):
                    snapshot_download(LTX_REPO, local_dir=MODELO, allow_patterns=["transformer_full/*"],
                                      token=os.environ.get("HF_TOKEN") or None)
                open(os.path.join(completo, ".ok"), "w").write("ok")
                print(f"[servidor] transformer_full baixado em {time.time() - t:.0f} s", flush=True)
            tcls = type(self.pipe.transformer)
            antigo = self.pipe.transformer
            try:
                novo = tcls.from_pretrained(MODELO, subfolder="transformer_full", dtype=torch.bfloat16)
            except TypeError:
                novo = tcls.from_pretrained(MODELO, subfolder="transformer_full", torch_dtype=torch.bfloat16)
            self.pipe.transformer = novo
            del antigo
            self.modo = "bf16-completo"
        if self.vram < 70:
            try:
                self.pipe.transformer.enable_layerwise_casting(storage_dtype=torch.float8_e4m3fn, compute_dtype=torch.bfloat16)
                self.modo = "fp8-armazenamento"
            except Exception as e:  # noqa
                print("[servidor] layerwise casting indisponível:", e, flush=True)
        self.na_gpu_ou_offload()
        if hasattr(self.pipe.vae, "enable_tiling"):
            self.pipe.vae.enable_tiling()
        self.tipo = tipo

    def na_gpu_ou_offload(self):
        """Com 70+ GB de VRAM deixa o pipeline inteiro na GPU (sem ida e volta pela RAM a cada clipe);
        se não couber, volta para o descarregamento por modelo."""
        if self.vram >= 70 and os.environ.get("GPU_SEM_OFFLOAD", "1") == "1":
            try:
                self.pipe.to("cuda")
                self.modo += "+gpu"
                return
            except torch.OutOfMemoryError:
                print("[servidor] não coube inteiro na GPU: usando offload", flush=True)
                self.pipe.to("cpu")
                torch.cuda.empty_cache()
        self.pipe.enable_model_cpu_offload()

    def carregar_qwen(self, job_id=None):
        from diffusers import QwenImageEditPlusPipeline
        if not os.path.isfile(os.path.join(QWEN_DIR, ".ok")):
            from huggingface_hub import snapshot_download
            t = time.time()
            with SinalDownload(job_id, "os pesos do Qwen", QWEN_DIR):
                snapshot_download(QWEN_REPO, local_dir=QWEN_DIR, token=os.environ.get("HF_TOKEN") or None)
            open(os.path.join(QWEN_DIR, ".ok"), "w").write("ok")
            print(f"[servidor] pesos do Qwen baixados em {time.time() - t:.0f} s", flush=True)
        self.pipe = QwenImageEditPlusPipeline.from_pretrained(QWEN_DIR, torch_dtype=torch.bfloat16)
        self.lightning = False
        try:
            # atalho Lightning (8 passos) fundido nos pesos antes do fp8: LoRA solto quebra com layerwise casting
            self.pipe.load_lora_weights(LIGHTNING[0], weight_name=LIGHTNING[1])
            self.pipe.fuse_lora()
            self.pipe.unload_lora_weights()
            self.lightning = True
        except Exception as e:  # noqa
            print("[servidor] Lightning indisponível:", e, flush=True)
        self.modo = "bf16"
        if self.vram < 70:
            try:
                self.pipe.transformer.enable_layerwise_casting(storage_dtype=torch.float8_e4m3fn, compute_dtype=torch.bfloat16)
                self.modo = "fp8-armazenamento"
            except Exception as e:  # noqa
                print("[servidor] layerwise casting indisponível (qwen):", e, flush=True)
        self.na_gpu_ou_offload()
        self.tipo = "qwen"

    def sequencial(self):
        if "+gpu" in self.modo:
            # 1º degrau: estava inteiro na GPU e faltou memória → offload por modelo
            self.pipe.to("cpu")
            torch.cuda.empty_cache()
            self.pipe.enable_model_cpu_offload()
            self.modo = self.modo.replace("+gpu", "")
            return True
        if self.modo.startswith("sequencial"):
            return False
        self.pipe.remove_all_hooks()
        torch.cuda.empty_cache()
        self.pipe.enable_sequential_cpu_offload()
        self.modo = "sequencial+" + self.modo
        return True


def carregar_motor(motor, base, alta, job):
    """Carrega o pipeline; no modo alto usa o transformer completo. Se não der, volta para o rápido (e avisa)."""
    if alta:
        try:
            if motor.tipo != base + "_alta":
                progresso(job["id"], f"gerando na {estado['gpu']} (qualidade alta: carregando o transformer completo do LTX)")
            motor.carregar(base + "_alta", job["id"])
            return True
        except Exception as erro:  # noqa
            progresso(job["id"], f"qualidade alta indisponível ({str(erro)[:200]}): gerando no modo rápido")
            motor.pipe, motor.tipo = None, None
            torch.cuda.empty_cache()
    motor.carregar(base, job["id"])
    return False


AUDIO_SR = 16000  # entrada do VAE de áudio do LTX-2 (mel 64 bins, hop 160, n_fft 1024)


def _hz_para_mel_slaney(f):
    f = torch.as_tensor(f, dtype=torch.float64)
    f_sp, min_log_hz, min_log_mel, logstep = 200.0 / 3, 1000.0, 15.0, math.log(6.4) / 27.0
    mel = f / f_sp
    return torch.where(f >= min_log_hz, min_log_mel + torch.log(torch.clamp(f, min=1e-10) / min_log_hz) / logstep, mel)


def _mel_para_hz_slaney(m):
    m = torch.as_tensor(m, dtype=torch.float64)
    f_sp, min_log_hz, min_log_mel, logstep = 200.0 / 3, 1000.0, 15.0, math.log(6.4) / 27.0
    return torch.where(m >= min_log_mel, min_log_hz * torch.exp(logstep * (m - min_log_mel)), f_sp * m)


def banco_mel(sr=AUDIO_SR, n_fft=1024, n_mels=64):
    """Banco de filtros mel igual ao torchaudio (mel_scale="slaney", norm="slaney", f_min=0, f_max=sr/2),
    sem depender do torchaudio (não está instalado no pod). Saída: [n_freqs, n_mels]."""
    n_freqs = n_fft // 2 + 1
    freqs = torch.linspace(0, sr / 2, n_freqs, dtype=torch.float64)
    m_pts = torch.linspace(float(_hz_para_mel_slaney(0.0)), float(_hz_para_mel_slaney(sr / 2)), n_mels + 2, dtype=torch.float64)
    f_pts = _mel_para_hz_slaney(m_pts)
    f_diff = f_pts[1:] - f_pts[:-1]
    slopes = f_pts.unsqueeze(0) - freqs.unsqueeze(1)
    down = -slopes[:, :-2] / f_diff[:-1]
    up = slopes[:, 2:] / f_diff[1:]
    fb = torch.clamp(torch.minimum(down, up), min=0.0)
    fb = fb * (2.0 / (f_pts[2:n_mels + 2] - f_pts[:n_mels])).unsqueeze(0)
    return fb.float()


def log_mel(onda, sr=AUDIO_SR, n_fft=1024, hop=160, n_mels=64):
    """Onda [canais, amostras] (16 kHz) → log-mel [1, canais, tempo, n_mels], como o AudioProcessor do LTX-2
    (MelSpectrogram power=1, janela hann, center=True, reflect; log(clamp(1e-5)))."""
    espec = torch.stft(onda.float(), n_fft=n_fft, hop_length=hop, win_length=n_fft, window=torch.hann_window(n_fft),
                       center=True, pad_mode="reflect", return_complex=True).abs()  # [C, freqs, T]
    mel = torch.matmul(espec.transpose(1, 2), banco_mel(sr, n_fft, n_mels))  # [C, T, n_mels]
    return torch.log(torch.clamp(mel, min=1e-5)).unsqueeze(0)


def ler_audio(caminho, sr=AUDIO_SR, segundos=None):
    """Decodifica qualquer áudio (mp3/wav/m4a) com o ffmpeg em estéreo float32 → tensor [2, amostras]."""
    import numpy as np
    import imageio_ffmpeg
    cmd = [imageio_ffmpeg.get_ffmpeg_exe(), "-loglevel", "error", "-i", caminho, "-ac", "2", "-ar", str(sr), "-f", "f32le", "-"]
    bruto = subprocess.run(cmd, check=True, capture_output=True).stdout
    onda = torch.from_numpy(np.frombuffer(bruto, dtype=np.float32).copy()).view(-1, 2).t().contiguous()
    if segundos is not None:
        alvo = int(round(segundos * sr))
        onda = onda[:, :alvo] if onda.shape[1] >= alvo else torch.nn.functional.pad(onda, (0, alvo - onda.shape[1]))
    return onda


def baixar_arquivo(url, destino):
    req = urllib.request.Request(url, headers={"user-agent": "darkfactory-gpu"})
    with urllib.request.urlopen(req, timeout=120) as r, open(destino, "wb") as f:
        f.write(r.read())
    return destino


def duracao_audio(caminho):
    return ler_audio(caminho).shape[1] / AUDIO_SR


def latentes_audio_fixo(pipe, caminho, segundos):
    """Voz fixa sincronizada (F-voz, 27/11): codifica a fala pronta (ElevenLabs) no VAE de áudio do LTX e devolve
    os latentes já normalizados e empacotados, no formato que o transformer recebe em audio_hidden_states."""
    onda = ler_audio(caminho, segundos=segundos)
    mel = log_mel(onda)
    vae = pipe.audio_vae
    dispositivo = next(vae.parameters()).device
    tipo = next(vae.parameters()).dtype
    with torch.no_grad():
        dist = vae.encode(mel.to(dispositivo, tipo)).latent_dist
        bruto = dist.mode() if hasattr(dist, "mode") else dist.mean  # [1, 8, L, 16]
    # o encoder causal devolve 1 quadro a mais; corta no tamanho que o pipeline usaria para essa duração (como o LTX oficial)
    por_s = getattr(pipe, "audio_sampling_rate", AUDIO_SR) / getattr(pipe, "audio_hop_length", 160) \
        / float(getattr(pipe, "audio_vae_temporal_compression_ratio", 4))
    bruto = bruto[:, :, :max(1, round(segundos * por_s))]
    limpo = pipe.prepare_audio_latents(latents=bruto.float(), noise_scale=0.0, dtype=torch.float32, device="cuda")
    print(f"[servidor] voz fixa: {segundos:.2f} s → mel {tuple(mel.shape)} → latentes {tuple(bruto.shape)}", flush=True)
    return bruto, limpo


def congelar_audio(transformer, limpo):
    """Durante toda a amostragem o transformer recebe o áudio LIMPO (timestep 0) no lugar do áudio que estaria sendo
    gerado: o vídeo é guiado pela fala pronta e a boca acompanha. Mesma ideia do A2VidPipeline oficial (áudio
    'frozen', noise_scale 0). Devolve o handle para remover o gancho depois."""
    def gancho(_modulo, args, kwargs):
        if "audio_hidden_states" in kwargs and kwargs["audio_hidden_states"] is not None:
            atual = kwargs["audio_hidden_states"]
            kwargs["audio_hidden_states"] = limpo.to(atual.device, atual.dtype).expand(atual.shape[0], -1, -1)
            if kwargs.get("audio_timestep") is not None:
                kwargs["audio_timestep"] = torch.zeros_like(kwargs["audio_timestep"])
            if kwargs.get("sigma") is not None:  # modelos que modulam pelo sigma: o do áudio também é 0 (áudio limpo)
                kwargs["audio_sigma"] = torch.zeros_like(kwargs["sigma"])
        return args, kwargs
    return transformer.register_forward_pre_hook(gancho, with_kwargs=True)


def gerar_clipe(motor, job):
    if (job.get("entrada") or {}).get("motor") == "h3-gpu":
        return motor.h3.gerar_clipe(motor, job)
    from diffusers.pipelines.ltx2.utils import DISTILLED_SIGMA_VALUES
    from diffusers.utils import encode_video, load_image
    import imageio_ffmpeg

    e = job.get("entrada") or {}
    # Voz fixa sincronizada: a fala chega pronta (audio_url, voz fixa do personagem) e o LTX só anima seguindo o áudio.
    audio_fixo = None
    if e.get("audio_url"):
        audio_fixo = baixar_arquivo(e["audio_url"], f"/root/fala-{job['id']}")
        dur_fala = duracao_audio(audio_fixo)
        folga = float(e.get("folga_s") if e.get("folga_s") is not None else 0.3)
        e = dict(e, duracao_s=max(float(e.get("duracao_s") or 0), dur_fala + folga))
        progresso(job["id"], f"voz fixa: fala de {dur_fala:.2f} s, clipe de {min(10.0, e['duracao_s']):.2f} s")
    dur = max(2.0, min(10.0, float(e.get("duracao_s") or 5)))
    seed = int(e.get("seed") or 1000)
    prompt = e.get("prompt_movimento") or e.get("prompt") or ""
    # prompt_exato (bateria 14/12): o texto vai como veio, sem nenhum acréscimo do worker. Sem ele, nada muda.
    exato = str(e.get("prompt_exato") or "").strip()
    # Voz nativa (padrão das novelas desde 18/11): o próprio LTX gera a fala junto com o vídeo (boca sincronizada).
    nativa = audio_fixo is None and bool(e.get("voz_nativa")) and bool(str(e.get("fala_texto") or "").strip())
    if exato:
        prompt = exato
    elif audio_fixo is not None:
        prompt = (prompt.rstrip(". ") + ". Only this character speaks, perfect lip sync"
                  + (", saying: \"" + str(e["fala_texto"]).strip() + "\"" if str(e.get("fala_texto") or "").strip() else "")
                  + ". The mouth moves only while the voice is heard and is closed and still before and after.")
    if nativa and not exato:
        prompt = (prompt.rstrip(". ") + ". Only this character speaks, in Brazilian Portuguese, with "
                  + (e.get("voz_descricao") or "an expressive voice") + ", perfect lip sync, saying: \""
                  + str(e["fala_texto"]).strip() + "\" Comedic soap-opera tone, quiet room ambience, no music.")
    quadros = round(dur * 24)
    gerar = 8 * math.ceil((quadros - 1) / 8) + 1
    vertical = e.get("aspecto") == "9:16"
    # Qualidade "alta" (só a novela das frutinhas, por decisão do Francisco em 18/11): amostragem completa do LTX
    # (mais passos, guidance e STG nos padrões do pipeline) em vez do atalho destilado de 8 passos. 4–6x mais lenta.
    alta = str(e.get("qualidade") or "").lower() == "alta"
    kwargs = dict(prompt=prompt, num_frames=gerar, frame_rate=24.0,
                  generator=torch.Generator("cuda").manual_seed(seed), output_type="np", return_dict=False)
    if alta:
        kwargs.update(num_inference_steps=int(e.get("passos") or os.environ.get("LTX_PASSOS_ALTA", "40")))
        if e.get("negative_prompt") or os.environ.get("LTX_NEGATIVO_ALTA"):
            kwargs["negative_prompt"] = e.get("negative_prompt") or os.environ["LTX_NEGATIVO_ALTA"]
        batida = {"t": time.time()}

        def a_cada_passo(pipe, i, t, cb_kwargs):
            # mantém o sinal "gerando na ..." vivo: um clipe alto leva 10–20 min e o tick religa a GPU após 15 min sem sinal
            if time.time() - batida["t"] > 90:
                batida["t"] = time.time()
                progresso(job["id"], f"gerando na {estado['gpu']} (qualidade alta, passo {i + 1}/{kwargs['num_inference_steps']})")
            return {}
    else:
        kwargs.update(sigmas=DISTILLED_SIGMA_VALUES, **DESTILADO)
    if e.get("imagem_url"):
        img = load_image(e["imagem_url"]).convert("RGB")
        img = ajustar_orientacao(img, e.get("aspecto"))
        if exato and e.get("aspecto") in ("9:16", "16:9"):
            img = recortar_proporcao(img, 9 / 16 if e.get("aspecto") == "9:16" else 16 / 9)  # sem esticar, sem faixa
        w, h = tamanho_ltx(*img.size)
        if (w, h) != img.size:
            img = img.resize((w, h))
        t_carga = time.time()
        alta = carregar_motor(motor, "i2v", alta, job)
        carga_s = time.time() - t_carga
        kwargs.update(image=img, width=w, height=h)
    else:
        w, h = (768, 1376) if vertical else (1376, 768)
        t_carga = time.time()
        alta = carregar_motor(motor, "t2v", alta, job)
        carga_s = time.time() - t_carga
        kwargs.update(width=w, height=h)
    if not alta and "num_inference_steps" in kwargs:  # caiu para o rápido ao carregar
        for k in ("num_inference_steps", "negative_prompt"):
            kwargs.pop(k, None)
        kwargs.update(sigmas=DISTILLED_SIGMA_VALUES, **DESTILADO)
    if alta and "callback_on_step_end" not in kwargs:
        try:
            import inspect
            if "callback_on_step_end" in inspect.signature(motor.pipe.__call__).parameters:
                kwargs["callback_on_step_end"] = a_cada_passo
        except Exception:  # noqa
            pass
    gancho = None
    if audio_fixo is not None:
        bruto_lat, limpo = latentes_audio_fixo(motor.pipe, audio_fixo, gerar / 24.0)
        kwargs["audio_latents"] = bruto_lat.float()
        gancho = congelar_audio(motor.pipe.transformer, limpo)
    t1 = time.time()
    try:
        video, audio_ltx = _amostrar(motor, kwargs, alta, job, DISTILLED_SIGMA_VALUES)
    finally:
        if gancho is not None:
            gancho.remove()
    alta = kwargs.pop("_alta_final", alta)
    gpu_s = time.time() - t1
    passos_usados = kwargs.get("num_inference_steps") or len(DISTILLED_SIGMA_VALUES)
    pico_gb = round(memoria.pico, 1) if memoria else None
    quadros_np = video[0]
    audio_np = audio_ltx[0].float().cpu() if (nativa and audio_ltx is not None) else None
    taxa_audio = getattr(getattr(motor.pipe, "vocoder", None), "config", None)
    taxa_audio = getattr(taxa_audio, "output_sampling_rate", 24000) if taxa_audio is not None else 24000
    del video, audio_ltx
    modo = motor.modo

    def finalizar():
        bruto, final = f"/root/bruto-{job['id']}.mp4", f"/root/clipe-{job['id']}.mp4"
        if audio_np is not None:
            encode_video(quadros_np, fps=24, audio=audio_np, audio_sample_rate=taxa_audio, output_path=bruto)
        else:
            encode_video(quadros_np, fps=24, output_path=bruto)
        escala = "720:1280" if h > w else "1280:720"
        tem_audio = audio_np is not None or audio_fixo is not None
        entradas = ["-i", bruto] + (["-i", audio_fixo] if audio_fixo is not None else [])
        # voz fixa: a fala original (ElevenLabs) vai intacta para o clipe, completada com silêncio até o fim
        mapa = (["-map", "0:v:0", "-map", "1:a:0", "-af", "apad", "-t", f"{quadros / 24:.3f}"] if audio_fixo is not None else [])
        subprocess.run([imageio_ffmpeg.get_ffmpeg_exe(), "-y", "-loglevel", "error", *entradas, *mapa, "-frames:v", str(quadros),
                        "-vf", f"scale={escala}:flags=lanczos,setsar=1", "-r", "24",
                        *(["-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-ac", "2"] if tem_audio else ["-an"]),
                        "-c:v", "libx264", "-crf", "16",
                        "-preset", "medium", "-pix_fmt", "yuv420p", "-movflags", "+faststart", final], check=True)
        url = enviar(job["id"], final, "clipe.mp4")
        for f in (bruto, final, audio_fixo):
            try:
                if f:
                    os.remove(f)
            except OSError:
                pass
        ew, eh = (int(x) for x in escala.split(":"))
        return {"url": url, "duracao_s": round(quadros / 24, 3), "largura": ew, "altura": eh, "quadros": quadros,
                "modo": modo + ("+alta" if alta else "") + ("+voz" if audio_np is not None else "")
                + ("+voz-fixa" if audio_fixo is not None else ""), "seed": seed,
                "tem_audio": tem_audio, "voz_fixa": audio_fixo is not None,
                # registro (bateria 14/12): o que foi enviado ao modelo e quanto levou
                "motor": "ltx-gpu", "modelo": LTX_REPO, "passos": passos_usados, "resolucao": f"{w}x{h}",
                "prompt_enviado": prompt, "tempos": {"baixar_e_carregar_s": round(carga_s, 1), "gerar_s": round(gpu_s, 1)},
                "memoria_max_gb": pico_gb}

    return finalizar, gpu_s


def _amostrar(motor, kwargs, alta, job, DISTILLED_SIGMA_VALUES):
    """Roda o pipeline com as mesmas proteções de antes (alta recusada → rápido; falta de memória → offload).
    Se cair para o rápido, grava kwargs["_alta_final"] = False para o resultado informar o modo real."""
    for tentativa in range(3):
        try:
            try:
                return motor.pipe(**kwargs)
            except (TypeError, ValueError) as erro:
                if not alta:
                    raise
                # se o modo alto não for aceito por este checkpoint, entrega no modo rápido em vez de falhar
                progresso(job["id"], f"qualidade alta recusada ({str(erro)[:200]}): gerando no modo rápido")
                for k in ("num_inference_steps", "negative_prompt", "callback_on_step_end"):
                    kwargs.pop(k, None)
                kwargs.update(sigmas=DISTILLED_SIGMA_VALUES, **DESTILADO)
                alta = False
                resultado = motor.pipe(**kwargs)
                kwargs["_alta_final"] = False
                return resultado
        except torch.OutOfMemoryError:
            torch.cuda.empty_cache()
            if tentativa < 2 and motor.sequencial():
                progresso(job["id"], "sem memória: mudando para descarregamento sequencial")
                continue
            raise


def limpar_disco(minimo_gb=15):
    """Se o disco do pod estiver quase cheio, apaga sobras (vídeos/imagens temporários e caches de pip/HF)."""
    import shutil, glob
    livre = shutil.disk_usage("/root").free / 2**30
    if livre >= minimo_gb:
        return
    print(f"[servidor] disco com {livre:.1f} GB livres: limpando temporários", flush=True)
    # Não apaga /root/imagem-*, bruto-* e clipe-*: são de entregas ainda em andamento na thread de fundo
    # (apagar ali causava FileNotFoundError no envio e mandava a imagem para o fallback pago). Cada entrega
    # já remove o próprio arquivo depois do upload.
    for padrao in ("/root/work/ref-*.png",):
        for f in glob.glob(padrao):
            try:
                os.remove(f)
            except OSError:
                pass
    shutil.rmtree(os.path.expanduser("~/.cache/pip"), ignore_errors=True)
    for x in glob.glob("/tmp/*"):
        if os.path.isdir(x):
            shutil.rmtree(x, ignore_errors=True)
    print(f"[servidor] disco agora com {shutil.disk_usage('/root').free / 2**30:.1f} GB livres", flush=True)


def baixar_imagem(url):
    from PIL import Image
    import io
    req = urllib.request.Request(url, headers={"user-agent": "darkfactory-gpu"})
    with urllib.request.urlopen(req, timeout=120) as r:
        return Image.open(io.BytesIO(r.read())).convert("RGB")


def gerar_imagem(motor, job):
    e = job.get("entrada") or {}
    modelo = e.get("modelo_imagem") or e.get("modelo") or "qwen-edit-gpu"
    if modelo in receitas.MODELOS:
        return motor.comfy.gerar_imagem(motor, job, modelo)
    vertical = e.get("aspecto") == "9:16"
    largura = int(e.get("largura") or (768 if vertical else 1376))
    altura = int(e.get("altura") or (1376 if vertical else 768))
    if e.get("aspecto") in ("9:16", "16:9") and (largura < altura) != vertical:
        largura, altura = altura, largura  # pedido 9:16 nunca gera imagem deitada (e vice-versa)
    largura, altura = max(256, largura // 16 * 16), max(256, altura // 16 * 16)
    seed = int(e.get("seed") or 42)
    motor.carregar("qwen", job["id"])
    passos = int(e.get("passos") or (8 if motor.lightning else 40))
    rapido = motor.lightning
    refs = [baixar_imagem(u) for u in (e.get("referencias_url") or [])][:3]
    prompt = (e.get("prompt") or "").strip()
    if str(e.get("prompt_exato") or "").strip():
        prompt = str(e["prompt_exato"]).strip()  # como veio, sem acréscimos
    else:
        if refs:
            prompt = ("Keep the exact faces, hair and outfits of the characters in the reference image(s). " + prompt)
        if e.get("estilo"):
            prompt += f" Style: {e['estilo']}."
    kw = dict(prompt=prompt, width=largura, height=altura, num_inference_steps=passos,
              true_cfg_scale=1.0 if rapido else 4.0, negative_prompt=" ",
              generator=torch.Generator("cuda").manual_seed(seed))
    if refs:
        kw["image"] = refs
    else:
        # O Qwen-Image-Edit exige uma imagem de entrada: cena sem personagem/referência recebia image=None e
        # quebrava (AttributeError ... 'NoneType' has no attribute 'size'), caindo no fallback pago. Usa uma tela
        # neutra do tamanho pedido e manda o modelo criar a cena do zero sobre ela.
        from PIL import Image
        kw["image"] = [Image.new("RGB", (largura, altura), (128, 128, 128))]
        kw["prompt"] = ("Replace the plain gray canvas entirely with a brand-new, fully detailed scene. " + prompt)
    t1 = time.time()
    img = motor.pipe(**kw).images[0]
    gpu_s = time.time() - t1
    modo = motor.modo

    def finalizar():
        arq = f"/root/imagem-{job['id']}.png"
        img.save(arq)
        url = enviar(job["id"], arq, "imagem.png", "image/png")
        try:
            os.remove(arq)
        except OSError:
            pass
        return {"url": url, "largura": img.width, "altura": img.height, "modelo": "qwen-image-edit-2509",
                "passos": passos, "seed": seed, "modo": modo}

    return finalizar, gpu_s


def concluir_falha(job_id):
    erro = traceback.format_exc()[-1500:]
    print(erro, flush=True)
    try:
        api("jobs/concluir", {"job_id": job_id, "status": "falhou", "erro": erro, "gpu": estado["gpu"]})
    except Exception as e:  # noqa
        print("[servidor] concluir falhou:", e, flush=True)


def capacidade_carregada(motor):
    t = motor.tipo or ""
    if not t:
        return None
    if t == "qwen":
        return (["imagem_gpu"], ["qwen-edit-gpu"])
    if t.startswith("comfy:"):
        return (["imagem_gpu"], [t[6:]])
    if t == "h3":
        return (["clipe"], ["h3-gpu"])
    return (["clipe"], ["ltx-gpu"])


def main():
    global memoria
    from concurrent.futures import ThreadPoolExecutor
    estado["gpu"] = torch.cuda.get_device_name(0)
    threading.Thread(target=batimento, daemon=True).start()
    threading.Thread(target=vigia_trava, daemon=True).start()
    memoria = MemoriaMax()
    motor = Motor()
    # Etapa 1 (14/12): nada é baixado nem carregado ao ligar. O 1º job da fila decide o modelo (LTX ou Qwen);
    # uma sessão só de imagens não baixa o LTX, e uma só de clipes não baixa o Qwen.
    estado["estado"] = "ligada"
    marcar("pronta para a fila")
    sinal()
    print(f"[servidor] pronta na {estado['gpu']}: o modelo carrega quando o 1º job pedir", flush=True)

    # ffmpeg + upload + concluir rodam aqui, enquanto a GPU já gera o próximo job
    fundo = ThreadPoolExecutor(max_workers=1)
    pendentes = []

    def entregar(job, finalizar, gpu_s, t_job):
        try:
            resultado = finalizar()
            api("jobs/concluir", {"job_id": job["id"], "status": "pronto", "resultado": resultado,
                                  "segundos_gpu": round(gpu_s, 1), "gpu": estado["gpu"],
                                  "custo_usd": round(gpu_s / 3600 * CUSTO_HORA, 4)})
            marcar(f"job {job['id']} entregue")
            print(f"[servidor] {job['id']}: pronto ({gpu_s:.0f} s de GPU, {time.time() - t_job:.0f} s no total)", flush=True)
        except Exception:  # noqa
            concluir_falha(job["id"])

    ociosa_desde = time.time()
    while True:
        pendentes = [f for f in pendentes if not f.done()]
        while len(pendentes) >= 2:
            pendentes[0].result()
            pendentes = [f for f in pendentes if not f.done()]
        # Primeiro pede o tipo do modelo que já está carregado (evita trocar LTX<->Qwen a cada job, que custa
        # minutos de GPU); só quando acabar esse tipo pede o outro.
        # Primeiro pede jobs do modelo que já está carregado (trocar de modelo custa minutos de GPU);
        # só quando acabarem pede qualquer job que este worker sabe rodar.
        atual = capacidade_carregada(motor)
        ordem = ([atual] if atual else []) + [(["clipe", "imagem_gpu"], CAPACIDADES)]
        job = None
        for tipos, capacidades in ordem:
            try:
                r = api("jobs/pegar", {"tipos": tipos, "gpu": estado["gpu"], "pod_id": POD, "capacidades": capacidades})
            except Exception as e:  # noqa
                print("[servidor] pegar falhou:", e, flush=True)
                r = {}
            job = r.get("job")
            if job:
                break
        if job:
            limpar_disco()
        if not job:
            if pendentes:
                time.sleep(5)
                continue
            if estado["estado"] != "ociosa":
                estado["estado"] = "ociosa"
                sinal()
            if time.time() - ociosa_desde > OCIOSA_MIN * 60:
                print(f"[servidor] {OCIOSA_MIN:.0f} min sem trabalho: encerrando", flush=True)
                fundo.shutdown(wait=True)
                return
            marcar("ociosa")
            time.sleep(15)
            continue
        estado["estado"] = "ligada"
        t_job = time.time()
        if memoria:
            memoria.zerar()
        try:
            progresso(job["id"], f"gerando na {estado['gpu']}")
            if job.get("tipo") == "imagem_gpu":
                finalizar, gpu_s = gerar_imagem(motor, job)
            else:
                finalizar, gpu_s = gerar_clipe(motor, job)
            pendentes.append(fundo.submit(entregar, job, finalizar, gpu_s, t_job))
            marcar(f"job {job['id']} gerado")
        except Exception:  # noqa
            concluir_falha(job["id"])
        ociosa_desde = time.time()


if __name__ == "__main__":
    main()
