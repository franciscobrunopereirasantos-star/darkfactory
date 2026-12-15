# Testes sem GPU e sem gasto da etapa 2 (modelos novos: H3-Image, Qwen 2.1, Klein no ComfyUI e H3 de vídeo no WanGP).
# Rodar: python ltx/teste_etapa2.py [pasta-da-bateria]   (a pasta tem fila.json e rodar_imagens.py; sem ela, pula essas partes)
import json, os, sys, types

AQUI = os.path.dirname(os.path.abspath(__file__))
BATERIA = sys.argv[1] if len(sys.argv) > 1 else ""
falhas = []


def confere(cond, msg):
    print(("OK   " if cond else "FALHA") + " " + msg)
    if not cond:
        falhas.append(msg)


# ---------- simulações mínimas (sem torch/diffusers de verdade) ----------
class Cuda:
    @staticmethod
    def get_device_properties(_):
        return types.SimpleNamespace(total_memory=48 * 2**30)

    @staticmethod
    def empty_cache():
        pass


torch = types.ModuleType("torch")
torch.cuda, torch.bfloat16, torch.float8_e4m3fn, torch.OutOfMemoryError = Cuda, "bf16", "fp8", MemoryError
sys.modules["torch"] = torch
os.environ.update(FABRICA_URL="http://fabrica.teste", FABRICA_WORKER_TOKEN="x", LTX_DIR="/tmp/teste2/ltx")
sys.path.insert(0, AQUI)
import receitas_imagem as R  # noqa: E402
import servidor_gpu as S  # noqa: E402

# 1) Receitas iguais às do teste às cegas (rodar_imagens.py), para os 3 modelos, com e sem referência
if BATERIA and os.path.isfile(os.path.join(BATERIA, "rodar_imagens.py")):
    sys.path.insert(0, BATERIA)
    import rodar_imagens as orig  # noqa: E402
    nomes = {"klein-gpu": "klein", "qwen21-gpu": "qwen21", "h3-image-gpu": "h3image"}
    for nosso, deles in nomes.items():
        for refs in ([], ["r1", "r2"], ["r1", "r2", "r3"]):
            p = ("x", None, None, refs, "um texto qualquer " + " ".join(f"[[{i}]]" for i in range(1, len(refs) + 1)))
            g1 = orig.receita(deles, p)
            g2 = R.receita(nosso, orig.texto(deles, p), [f"{r}.png" for r in refs], orig.SEED, orig.W, orig.H, prefixo="x")
            g2[str(len(g2))]["inputs"]["filename_prefix"] = g1[str(len(g1))]["inputs"]["filename_prefix"]
            confere(g1 == g2, f"receita {nosso} com {len(refs)} referência(s) idêntica à do teste às cegas")
else:
    print("(pulei a comparação com rodar_imagens.py: pasta da bateria não informada)")

# 2) Texto da fila.json chega ao ComfyUI sem mudança; referências citadas batem com as imagens
fila = None
if BATERIA and os.path.isfile(os.path.join(BATERIA, "fila.json")):
    fila = json.load(open(os.path.join(BATERIA, "fila.json"), encoding="utf-8"))
    ok_txt = ok_refs = True
    for im in fila["imagens"]:
        refs = [f"r{i}.png" for i in range(1, len(im["referencias"]) + 1)]
        g = R.receita(im["modelo_imagem"], im["prompt"], refs, im["seed"], im["largura"], im["altura"])
        textos = [v for n in g.values() for k, v in n["inputs"].items() if k in ("text", "prompt")]
        ok_txt &= im["prompt"] in textos
        ok_refs &= sum(1 for n in g.values() if n["class_type"] == "LoadImage") == len(im["referencias"])
    confere(ok_txt, f"os {len(fila['imagens'])} textos de imagem chegam ao ComfyUI exatamente como na fila.json")
    confere(ok_refs, "cada imagem recebe exatamente as referências da fila.json")
    confere(max(len(i["prompt"]) for i in fila["imagens"]) <= 4000 and max(len(c["prompt_final"]) for c in fila["clipes"]) <= 4000,
            "maior prompt (imagem 1.989 / clipe 1.384 letras) cabe no prompt_exato (até 4.000)")

# 3) prompt_h3 do worker = promptH3 da fábrica (prompt-h3.ts)
e = {"prompt_movimento": "Zeca acena.", "fala_texto": "Oi!", "voz_descricao": "voz grave"}
esperado = ("integrated_multimodal_description: [Shot 1] Zeca acena. The speaker says (S1) <d>[Portuguese] Oi!</d> The speech completes "
            "naturally within the shot with precise lip synchronization. The camera holds still, one single continuous take.\n"
            "overall_soundscape: clear synchronized close voice of the speaker (S1): Brazilian Portuguese, São Paulo accent, voz grave.\n"
            "non_diegetic_music: None.")
confere(S.prompt_h3(e) == esperado, "prompt_h3 (sem prompt_exato) igual ao promptH3 da fábrica")
confere(S.prompt_h3({"prompt_movimento": "Céu."}).endswith("overall_soundscape: ambient sound only.\nnon_diegetic_music: None."),
        "prompt_h3 sem fala: só som ambiente")

# 4) Corte e tamanho: a mesma imagem entra igual nos dois motores, sem esticar e sem faixa
from PIL import Image  # noqa: E402
im = Image.new("RGB", (1536, 2688), (10, 20, 30))
a = S.ajustar_tamanho(im, 768, 1344)
confere(a.size == (768, 1344), "H3-Image (1536x2688) reduzido para 768x1344")
b = S.ajustar_tamanho(Image.new("RGB", (768, 1344)), 720, 1280)
confere(b.size == (720, 1280), "768x1344 cortado no centro para 720x1280 (H3 de vídeo)")
c = S.recortar_proporcao(Image.new("RGB", (768, 1344)), 9 / 16)
confere(abs(c.size[0] / c.size[1] - 9 / 16) < 0.002 and c.size[1] == 1344, f"corte 9:16 sem esticar ({c.size})")

# 5) Ordem de pedido à fábrica: primeiro o modelo carregado, depois tudo que o worker sabe rodar
m = types.SimpleNamespace(tipo=None)
confere(S.capacidade_carregada(m) is None, "nada carregado: pede tudo de uma vez")
for tipo, esp in (("i2v", (["clipe"], ["ltx-gpu"])), ("qwen", (["imagem_gpu"], ["qwen-edit-gpu"])),
                  ("comfy:qwen21-gpu", (["imagem_gpu"], ["qwen21-gpu"])), ("h3", (["clipe"], ["h3-gpu"]))):
    m.tipo = tipo
    confere(S.capacidade_carregada(m) == esp, f"{tipo} carregado: pede primeiro {esp[1][0]}")
confere(set(S.CAPACIDADES) == {"ltx-gpu", "qwen-edit-gpu", "h3-gpu", "h3-image-gpu", "qwen21-gpu", "klein-gpu"},
        "capacidades declaradas: os 6 modelos de GPU")

# 6) Um modelo na memória por vez
eventos = []
mot = S.Motor.__new__(S.Motor)
mot.pipe, mot.tipo = object(), "i2v"
mot.comfy = types.SimpleNamespace(liberar=lambda: eventos.append("comfy-livre"))
mot.h3 = types.SimpleNamespace(parar=lambda: eventos.append("h3-parado"))
mot.preparar("comfy:qwen21-gpu")
confere(mot.pipe is None and mot.tipo is None, "LTX → ComfyUI: solta o pipeline do LTX")
mot.tipo = "comfy:qwen21-gpu"
mot.preparar("comfy:klein-gpu")
confere(eventos == ["comfy-livre"], "Qwen 2.1 → Klein: pede /free ao ComfyUI antes de carregar o outro")
mot.tipo = "comfy:klein-gpu"
mot.preparar("h3")
confere(eventos == ["comfy-livre", "comfy-livre"] and mot.tipo is None, "ComfyUI → H3: libera o ComfyUI")
mot.tipo = "h3"
mot.preparar("i2v")
confere(eventos[-1] == "h3-parado", "H3 → LTX: encerra o processo do WanGP")
eventos.clear()
mot.tipo = "comfy:klein-gpu"
mot.preparar("comfy:klein-gpu")
confere(eventos == [], "mesmo modelo: não solta nada")

# 7) h3_servico.py: fala com o WanGP como na rodada 2 (WanGP simulado)
import subprocess, tempfile, textwrap  # noqa: E402
raiz = tempfile.mkdtemp()
os.makedirs(os.path.join(raiz, "shared"))
open(os.path.join(raiz, "shared", "__init__.py"), "w").close()
open(os.path.join(raiz, "shared", "api.py"), "w").write(textwrap.dedent('''
    import json, os, types
    class Job:
        def __init__(self, d): self.d = d; self.events = types.SimpleNamespace(iter=lambda timeout=1: iter([types.SimpleNamespace(kind="progress", data=types.SimpleNamespace(current_step=1))]))
        def result(self):
            arq = os.path.join(os.environ["H3_SAIDA"], "saida.mp4"); open(arq, "w").write(json.dumps(self.d))
            return types.SimpleNamespace(success=True, generated_files=[arq], errors=[])
    class S:
        def get_default_settings(self, mt): return {"num_inference_steps": 6, "prompt": "padrao"}
        def submit_task(self, d): return Job(d)
    def init(root=None, output_dir=None): print("WanGP banner na saída"); return S()
'''))
env = dict(os.environ, WANGP_DIR=raiz, H3_SAIDA=os.path.join(raiz, "out"))
pedido = {"prompt": "integrated_multimodal_description: [Shot 1] X", "imagem": "/tmp/a.png", "seed": 2001, "resolucao": "720x1280", "duracao_s": 5}
r = subprocess.run([sys.executable, os.path.join(AQUI, "h3_servico.py")], input=json.dumps(pedido) + "\n", capture_output=True, text=True, env=env, timeout=60)
linhas = [json.loads(x[5:]) for x in r.stdout.splitlines() if x.startswith("##H3 ")]
fim = linhas[-1] if linhas else {}
enviado = json.load(open(fim["arquivo"])) if fim.get("ok") else {}
confere(linhas and linhas[0].get("pronto"), "h3_servico avisa que está pronto (e ignora o resto da saída do WanGP)")
confere(fim.get("ok") and fim.get("passos") == 6, "h3_servico devolve o arquivo e os 6 passos")
confere(enviado.get("model_type") == "minimax_h3_fl2va_hyperflow" and enviado.get("prompt") == pedido["prompt"]
        and enviado.get("video_length") == "5s" and enviado.get("resolution") == "720x1280" and enviado.get("seed") == 2001
        and enviado.get("image_start") == "/tmp/a.png", "h3_servico manda ao WanGP modelo, texto, 5s, 720x1280, semente e imagem sem mudança")

# 8) LTX com prompt_exato: o texto vai como veio (sem "Comedic soap-opera tone..."); sem ele, nada muda
import numpy as np  # noqa: E402
capturado = {}
torch.Generator = lambda dev: types.SimpleNamespace(manual_seed=lambda s: s)
du = types.ModuleType("diffusers.utils")
du.load_image = lambda u: Image.new("RGB", (768, 1344))
du.encode_video = lambda *a, **k: None
lu = types.ModuleType("diffusers.pipelines.ltx2.utils")
lu.DISTILLED_SIGMA_VALUES = [1.0, 0.99, 0.98, 0.97, 0.96, 0.9, 0.7, 0.4]
for nome, mod in (("diffusers", types.ModuleType("diffusers")), ("diffusers.utils", du), ("diffusers.pipelines", types.ModuleType("x")),
                  ("diffusers.pipelines.ltx2", types.ModuleType("y")), ("diffusers.pipelines.ltx2.utils", lu),
                  ("imageio_ffmpeg", types.ModuleType("imageio_ffmpeg"))):
    sys.modules[nome] = mod


def pipe(**kw):
    capturado.update(kw)
    return np.zeros((1, 2, 4, 4, 3)), None


mot2 = types.SimpleNamespace(tipo="i2v", modo="bf16", pipe=pipe, carregar=lambda *a: None)
S.carregar_motor = lambda motor, base, alta, job: False
S.progresso = lambda *a, **k: None
base = {"imagem_url": "u", "aspecto": "9:16", "seed": 2001, "duracao_s": 5, "voz_nativa": True, "fala_texto": "Oi!",
        "voz_descricao": "voz grave", "prompt_movimento": "Zeca acena."}
texto = "Vertical realistic cinematic video. Only Zeca speaks, saying: \"Oi!\" Tender, heartfelt, natural tone."
S.gerar_clipe(mot2, {"id": "j1", "entrada": dict(base, prompt_exato=texto)})
confere(capturado.get("prompt") == texto, "LTX com prompt_exato recebe o texto exatamente como veio")
confere((capturado.get("width"), capturado.get("height")) == (768, 1376), f"LTX com prompt_exato: imagem 9:16 sem esticar ({capturado.get('width')}x{capturado.get('height')})")
capturado.clear()
S.gerar_clipe(mot2, {"id": "j2", "entrada": base})
confere(capturado.get("prompt", "").endswith("Comedic soap-opera tone, quiet room ambience, no music.") and (capturado.get("width"), capturado.get("height")) == (768, 1344),
        "LTX sem prompt_exato: igual a antes (mesmo acréscimo e mesmo tamanho)")

# 9) garantir_espaco com disco cheio e modelos que nunca foram baixados neste pod (falha da bateria de 14/12)
import tempfile  # noqa: E402
raiz = tempfile.mkdtemp()
grande = os.path.join(raiz, "grande.safetensors")
open(grande, "wb").write(b"x" * 1000)
os.makedirs(os.path.join(raiz, "ComfyUI", "models", "unet"), exist_ok=True)
os.rename(grande, os.path.join(raiz, "ComfyUI", "models", "unet", "grande.safetensors"))
livre = [5.0]
S.RAIZ, S.MODELO, S.QWEN_DIR = raiz, os.path.join(raiz, "ltx-nao-existe"), os.path.join(raiz, "qwen-nao-existe")
S.espaco_livre_gb = lambda: livre[0]
apagados = []
_rm = os.remove
os.remove = lambda c: (apagados.append(c), _rm(c), livre.__setitem__(0, 500.0))
try:
    S.garantir_espaco(50)
    confere(len(apagados) == 1 and apagados[0].endswith("grande.safetensors"),
            "garantir_espaco ignora pastas que não existem e libera o que existe")
except Exception as e:  # noqa: BLE001
    confere(False, f"garantir_espaco quebrou com pasta inexistente: {e!r}")
finally:
    os.remove = _rm

# 10) Conferência de fala do H3 (bateria 14/12: "madandro", "mulheres", "É." inventado)
confere(S.comparar_fala("Minha reputação de malandro acaba hoje, mulher!", "minha reputacao de malandro acaba hoje mulher") == [],
        "fala igual (sem acento, maiúscula e pontuação) passa")
confere(S.comparar_fala("Minha reputação de malandro acaba hoje, mulher!", "Minha reputação de madandro acaba hoje, mulheres!")
        == ['trocou "malandro" por "madandro"', 'trocou "mulher" por "mulheres"'], "palavra trocada é apontada")
confere(S.comparar_fala("Bianca, não conta o que tem aqui!", "É. Bianca, não conta o que tem aqui!") == ['inventou "e"'],
        "palavra inventada antes da fala é apontada")
confere(S.comparar_fala("Não fecha a padaria", "") == ['faltou "nao fecha a padaria"'], "clipe mudo: fala inteira faltando")

# 11) Clipe H3 com fala: gera, confere, refaz 1 vez com semente + 1 e anota no job
try:
    import imageio_ffmpeg  # noqa: E402  (no pod vem com o worker)
except ImportError:
    imageio_ffmpeg = sys.modules["imageio_ffmpeg"] = types.ModuleType("imageio_ffmpeg")
if not hasattr(imageio_ffmpeg, "get_ffmpeg_exe"):
    imageio_ffmpeg.get_ffmpeg_exe = lambda: "ffmpeg"


def rodar_h3(ouvidos, fala="Minha reputação de malandro acaba hoje, mulher!", falha_2=False):
    h = S.H3Video()
    pedidos, eventos = [], []
    h.instalar = lambda job_id: 0.0
    h.ligar = lambda: None

    def pedir(job, p):
        pedidos.append(p)
        if p.get("cmd") == "transcrever":
            raise AssertionError("transcrição deve passar por _transcrever")
        if falha_2 and len(pedidos) == 2:
            return {"ok": False, "erro": "sem memória"}
        return {"ok": True, "arquivo": f"/tmp/h3-{p['seed']}.mp4", "passos": 6, "modelo": "minimax_h3_fl2va_hyperflow"}
    fila_ouvidos = list(ouvidos)
    h._pedir = pedir
    h._transcrever = lambda job, video: fila_ouvidos.pop(0)
    mot = types.SimpleNamespace(tipo="h3", preparar=lambda alvo: None)
    antes = (S.baixar_imagem, S.ajustar_tamanho, S.progresso, S.enviar, S.subprocess.run)
    S.baixar_imagem = lambda url: None
    S.ajustar_tamanho = lambda img, w, h_: types.SimpleNamespace(save=lambda p: None)
    S.progresso = lambda job_id, msg, dados=None: eventos.append(msg)
    S.enviar = lambda job_id, arq, nome, tipo="video/mp4": "https://x/clipe.mp4"
    S.subprocess.run = lambda *a, **k: None
    try:
        fin, _ = h.gerar_clipe(mot, {"id": "j1", "entrada": {"imagem_url": "u", "seed": 2003, "fala_texto": fala, "prompt_exato": "P"}})
        return fin(), [p.get("seed") for p in pedidos], eventos
    finally:
        S.baixar_imagem, S.ajustar_tamanho, S.progresso, S.enviar, S.subprocess.run = antes


res, seeds, ev = rodar_h3(["Minha reputação de madandro acaba hoje, mulheres!", "Minha reputação de malandro acaba hoje, mulher!"])
confere(seeds == [2003, 2004] and res["seed"] == 2004 and res["fala"]["conferida"] is True and res["fala"]["refeito"] is True
        and res["fala"]["seed_original"] == 2003, "fala trocada: refaz 1 vez com semente + 1 e entrega a versão certa")
confere(any("refazendo 1 vez" in m for m in ev), "o refazer fica anotado nos eventos do job")
res, seeds, _ = rodar_h3(["Minha reputação de madandro acaba hoje, mulher!", "É. Minha reputação de madandro acaba hoje, mulheres!"])
confere(seeds == [2003, 2004] and res["seed"] == 2003 and res["fala"]["conferida"] is False and res["fala"]["tentativa_2"]["seed"] == 2004,
        "2ª tentativa pior: entrega a 1ª, marca fala não conferida e não tenta uma 3ª vez")
res, seeds, _ = rodar_h3(["Minha reputação de malandro acaba hoje, mulher!"])
confere(seeds == [2003] and res["fala"]["conferida"] is True and res["fala"]["refeito"] is False, "fala certa de primeira: não refaz")
res, seeds, _ = rodar_h3([None])
confere(seeds == [2003] and res["fala"]["conferida"] is None, "transcrição indisponível: entrega sem refazer e anota")
res, seeds, _ = rodar_h3([], fala="")
confere(seeds == [2003] and "fala" not in res, "clipe sem fala: não confere")
res, seeds, _ = rodar_h3(["Minha reputação de madandro acaba hoje, mulher!"], falha_2=True)
confere(seeds == [2003, 2004] and res["seed"] == 2003 and res["fala"]["tentativa_2"].get("erro"), "refazer falhou: entrega a 1ª e anota o erro")

# 12) h3_servico.py: comando de transcrição responde sem quebrar o laço (Whisper simulado)
open(os.path.join(raiz, "transformers.py"), "w").write(
    "def pipeline(*a, **k):\n    return lambda entrada, generate_kwargs=None: {'text': ' olá mundo '}\n")
import wave  # noqa: E402
wav = os.path.join(raiz, "f.wav")
with wave.open(wav, "wb") as w:
    w.setnchannels(1); w.setsampwidth(2); w.setframerate(16000); w.writeframes(b"\0\0" * 1600)
cmds = json.dumps({"cmd": "transcrever", "wav": wav}) + "\n" + json.dumps(pedido) + "\n"
env_t = dict(env, PYTHONPATH=raiz + os.pathsep + os.path.dirname(raiz))
falso_torch = os.path.join(raiz, "torch.py")
open(falso_torch, "w").write("float16 = 'f16'\n")
r = subprocess.run([sys.executable, os.path.join(AQUI, "h3_servico.py")], input=cmds, capture_output=True, text=True, env=env_t, timeout=60)
linhas = [json.loads(x[5:]) for x in r.stdout.splitlines() if x.startswith("##H3 ")]
finais = [x for x in linhas if "progresso" not in x]
confere(len(finais) == 3 and finais[1].get("texto") == "olá mundo" and finais[2].get("ok") and finais[2].get("passos") == 6,
        "h3_servico transcreve a fala e continua atendendo")

print("\n" +("TUDO OK" if not falhas else f"{len(falhas)} FALHA(S)"))
sys.exit(1 if falhas else 0)
