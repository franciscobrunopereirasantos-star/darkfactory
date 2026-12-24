# Worker de CPU do "Animar história" (DarkFactory): corta e transcreve (H2) e monta o vídeo (H4).
# Pega jobs em /api/public/fabrica/animar-historia/worker/* (mesmo contrato dos Cortes Animados):
#   historia_transcrever  baixa o vídeo enviado, mede a duração do arquivo inteiro, corta o trecho
#                         [trecho_ini_s, trecho_fim_s], tira o áudio (16 kHz mono) e transcreve palavra a palavra
#                         (parakeet local, CPU). Sobe trecho.mp4, audio.wav, palavras.json e transcricao.txt.
#                         Os tempos das palavras contam do início do trecho.
#   historia_montar       baixa o trecho, as imagens das cenas (e bocas fechadas) e as expressões do narrador pelos
#                         links assinados em entrada.arquivos, monta o vídeo 1080x1920 (montar.py, igual ao do PC),
#                         confere (sem tela preta, duração, áudio) e sobe video.mp4. Grátis: só CPU.
# A história em cenas (IA de texto), a aprovação e o custo ficam no app. Aqui não há imagem, voz nem GPU.
#
# Uso: python animar_historia/worker.py          (fila real; precisa FABRICA_URL e FABRICA_WORKER_TOKEN)
#      AH_SIMULADO=<pasta> python ...             (teste local: jobs em <pasta>/jobs/*.json, saídas em <pasta>/saida)
# Repositório público: nada de fala, crédito, custo ou chave em log. Logs só com id, contagem e tempo.
import json, os, re, subprocess, sys, tempfile, threading, time, traceback, urllib.error, urllib.request, wave
from pathlib import Path

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))  # montar.py, ao lado

BASE = os.environ.get("FABRICA_URL", "").rstrip("/")
PREVIA = "https://id-preview--4717c145-2fba-4470-a632-b92b0097b283.lovable.app"
if os.environ.get("FABRICA_URL_PEDIDA", "").rstrip("/") == PREVIA:  # aceite na prévia, antes de publicar
    BASE = PREVIA
TOKEN = os.environ.get("FABRICA_WORKER_TOKEN", "")
MAX_MIN = float(os.environ.get("MAX_MINUTOS", "50"))
SIM = os.environ.get("AH_SIMULADO")
TIPOS = ["historia_transcrever", "historia_montar"]
ROTA = "/api/public/fabrica/animar-historia/worker/"


def log(*a):
    print(time.strftime("%H:%M:%S"), *a, flush=True)


def mmss(t):
    return f"{int(t // 60):02d}:{t % 60:04.1f}"


class Recusado(Exception):
    """Pedido que não deve ser tentado de novo (trecho fora do vídeo, sem fala, arquivo sem áudio)."""


# ---------------------------------------------------------------- API
def api(acao, corpo):
    if SIM:
        return api_simulada(acao, corpo)
    if not BASE or not TOKEN:
        raise RuntimeError("FABRICA_URL e FABRICA_WORKER_TOKEN precisam estar configurados")
    dados = json.dumps(corpo).encode()
    for tentativa in range(4):
        try:
            req = urllib.request.Request(BASE + ROTA + acao, data=dados, method="POST",
                                         headers={"content-type": "application/json", "authorization": f"Bearer {TOKEN}"})
            with urllib.request.urlopen(req, timeout=60) as r:
                return json.loads(r.read() or b"{}")
        except urllib.error.HTTPError as e:
            txt = e.read().decode(errors="replace")[:300]
            if e.code < 500 or tentativa == 3:
                raise RuntimeError(f"API {acao} {e.code}: {txt}")
        except Exception:
            if tentativa == 3:
                raise
        time.sleep(3 * (tentativa + 1))


def api_simulada(acao, corpo):
    pasta = Path(SIM)
    (pasta / "saida").mkdir(exist_ok=True)
    if acao == "pegar":
        for f in sorted((pasta / "jobs").glob("*.json")):
            job = json.loads(f.read_text(encoding="utf-8"))
            if job["tipo"] in corpo.get("tipos", TIPOS) and not (pasta / "saida" / (job["id"] + ".concluido.json")).exists():
                return {"job": job}
        return {"job": None}
    if acao == "upload-url":
        nome = corpo["nome"]
        return {"upload_url": "file://" + str(pasta / "saida" / f"{corpo['job_id']}-{nome}"),
                "path": f"animar-historia/PEDIDO/prep/{nome}"}
    if acao == "progresso":
        return {"ok": True}
    if acao == "concluir":
        (pasta / "saida" / (corpo["job_id"] + ".concluido.json")).write_text(
            json.dumps(corpo, ensure_ascii=False, indent=1), encoding="utf-8")
        return {"ok": True}


def baixar(url, destino):
    if url.startswith("file://") or os.path.exists(url):
        import shutil
        shutil.copy(url.replace("file://", ""), destino)
        return
    for tentativa in range(4):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "DarkFactory-worker"}), timeout=180) as r, \
                    open(destino, "wb") as f:
                while True:
                    b = r.read(1 << 20)
                    if not b:
                        break
                    f.write(b)
            if os.path.getsize(destino) > 1000:
                return
        except Exception as e:
            if tentativa == 3:
                raise RuntimeError(f"download falhou: {e}")
        time.sleep(3 * (tentativa + 1))
    raise RuntimeError("download veio vazio")


def subir(job_id, nome, arquivo, tipo):
    """Pede URL assinada para animar-historia/<pedido>/prep/<nome> e envia o arquivo. Devolve o caminho no storage."""
    up = api("upload-url", {"job_id": job_id, "nome": nome})
    url = up["upload_url"]
    if url.startswith("file://"):
        import shutil
        shutil.copy(arquivo, url[7:])
        return up["path"]
    dados = open(arquivo, "rb").read()
    for tentativa in range(3):
        try:
            req = urllib.request.Request(url, data=dados, method="PUT", headers={"content-type": tipo, "x-upsert": "true"})
            with urllib.request.urlopen(req, timeout=600) as r:
                if r.status < 300:
                    return up["path"]
        except Exception as e:
            if tentativa == 2:
                raise RuntimeError(f"upload de {nome} falhou: {e}")
        time.sleep(5)
    raise RuntimeError(f"upload de {nome} falhou")


def sh(*cmd):
    r = subprocess.run(cmd, capture_output=True, text=True, errors="replace")
    if r.returncode:
        raise RuntimeError(f"{cmd[0]} falhou: {r.stderr[-800:]}")
    return r.stdout


def duracao(arquivo):
    s = sh("ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", arquivo).strip()
    try:
        return float(s)
    except ValueError:
        raise Recusado("não consegui medir a duração do vídeo enviado")


def tem_audio(arquivo):
    return bool(sh("ffprobe", "-v", "error", "-select_streams", "a", "-show_entries", "stream=index", "-of", "csv=p=0", arquivo).strip())


# ---------------------------------------------------------------- transcrição (parakeet local, CPU), igual à dos Cortes
_modelo = None


def transcrever(wav):
    global _modelo
    import onnx_asr
    if _modelo is None:
        _modelo = onnx_asr.load_model("nemo-parakeet-tdt-0.6b-v3", quantization="int8").with_timestamps()
    w = wave.open(wav)
    sr = w.getframerate()
    a = np.frombuffer(w.readframes(w.getnframes()), np.int16).astype(np.float32) / 32768
    fr = int(.05 * sr)
    en = np.sqrt(np.mean(a[:len(a) // fr * fr].reshape(-1, fr) ** 2, axis=1)) if len(a) >= fr else np.zeros(1)
    pts = [0]
    while len(a) - pts[-1] > 24 * sr:  # pedaços de ~20 s cortados no ponto mais silencioso
        alvo = pts[-1] + 20 * sr
        i0, i1 = (alvo - 4 * sr) // fr, min((alvo + 4 * sr) // fr, len(en))
        pts.append((i0 + int(np.argmin(en[i0:i1]))) * fr)
    pts.append(len(a))
    pal = []
    for k in range(len(pts) - 1):
        ini, fim = pts[k], pts[k + 1]
        r = _modelo.recognize(a[ini:fim], sample_rate=sr)
        off = ini / sr
        cur = None
        for tk, t in zip(r.tokens, r.timestamps):
            if tk.startswith(" ") or cur is None:
                if cur:
                    pal.append(cur)
                cur = [tk.strip(), round(off + t, 2), round(off + t + .2, 2)]
            else:
                cur[0] += tk
                cur[2] = round(off + t + .2, 2)
        if cur:
            pal.append(cur)
        if k % 15 == 0:
            log(f"  transcrição {mmss(fim / sr)} / {mmss(len(a) / sr)}")
    pal = [p for p in pal if p[0]]
    for i in range(len(pal) - 1):
        pal[i][2] = min(max(pal[i][2], pal[i][1] + .12), pal[i + 1][1])
    return pal


def texto_para_ia(pal):
    """Linhas [mm:ss.s–mm:ss.s] fala, como o transcricao.txt do PC (entrada da história em cenas)."""
    linhas, cur = [], []
    for i, p in enumerate(pal):
        cur.append(p)
        pausa = pal[i + 1][1] - p[2] if i + 1 < len(pal) else 9
        if (p[0][-1:] in ".?!" and len(cur) >= 6) or pausa > .8 or len(cur) >= 30:
            linhas.append(f"[{mmss(cur[0][1])}–{mmss(cur[-1][2])}] " + " ".join(x[0] for x in cur))
            cur = []
    if cur:
        linhas.append(f"[{mmss(cur[0][1])}–{mmss(cur[-1][2])}] " + " ".join(x[0] for x in cur))
    return "\n".join(linhas) + "\n"


# ---------------------------------------------------------------- historia_transcrever
def ler_trecho(e, dur):
    """Confere o trecho pedido contra a duração medida. Sem trecho: o vídeo inteiro."""
    try:
        ini = float(e.get("trecho_ini_s") or 0)
        fim = float(e["trecho_fim_s"]) if e.get("trecho_fim_s") not in (None, "") else dur
    except (TypeError, ValueError):
        raise Recusado("o trecho escolhido não é um número de segundos")
    if ini < 0:
        raise Recusado("o início do trecho não pode ser negativo")
    if fim > dur + .5:
        raise Recusado(f"o trecho termina em {mmss(fim)}, mas o vídeo enviado tem {mmss(dur)}")
    fim = min(fim, dur)
    if fim - ini < 1:
        raise Recusado("o trecho escolhido tem menos de 1 segundo")
    return round(ini, 2), round(fim, 2)


def job_transcrever(job, tmp):
    e = job["entrada"]
    if e.get("modulo") != "animar_historia":
        raise Recusado("job sem modulo animar_historia")
    original = os.path.join(tmp, "original")
    baixar(e["video_url"], original)
    dur = duracao(original)
    if not tem_audio(original):
        raise Recusado("o vídeo enviado não tem áudio")
    ini, fim = ler_trecho(e, dur)
    log(f"  vídeo {mmss(dur)}, trecho {mmss(ini)}–{mmss(fim)}")
    # corte preciso (reencodando): o áudio original fica igual e as palavras contam do início do trecho
    trecho = os.path.join(tmp, "trecho.mp4")
    sh("ffmpeg", "-y", "-loglevel", "error", "-ss", f"{ini}", "-i", original, "-t", f"{fim - ini}",
       "-map", "0:v:0?", "-map", "0:a:0", "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p",
       "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", trecho)
    wav = os.path.join(tmp, "audio.wav")
    sh("ffmpeg", "-y", "-loglevel", "error", "-ss", f"{ini}", "-i", original, "-t", f"{fim - ini}",
       "-vn", "-ac", "1", "-ar", "16000", wav)  # do original, sem passar pelo AAC do trecho
    t0 = time.time()
    pal = transcrever(wav)
    if not pal:
        raise Recusado("nenhuma fala reconhecida no trecho escolhido")
    log(f"  {len(pal)} palavras em {time.time() - t0:.0f}s")
    trecho_s = round(duracao(trecho), 2)
    fj = os.path.join(tmp, "palavras.json")
    json.dump(pal, open(fj, "w", encoding="utf-8"), ensure_ascii=False)
    texto = texto_para_ia(pal)
    ft = os.path.join(tmp, "transcricao.txt")
    open(ft, "w", encoding="utf-8").write(texto)
    return {
        "duracao_s": round(dur, 2), "trecho_ini_s": ini, "trecho_fim_s": fim, "trecho_s": trecho_s,
        "palavras": len(pal),
        "trecho_path": subir(job["id"], "trecho.mp4", trecho, "video/mp4"),
        "audio_path": subir(job["id"], "audio.wav", wav, "audio/wav"),
        "palavras_path": subir(job["id"], "palavras.json", fj, "application/json"),
        "transcricao_path": subir(job["id"], "transcricao.txt", ft, "text/plain; charset=utf-8"),
        "transcricao_texto": texto,
    }


# ---------------------------------------------------------------- historia_montar
CHAVE_OK = re.compile(r"^(trecho|cena:[A-Za-z0-9_-]{1,20}|boca:[A-Za-z0-9_-]{1,20}|narrador:(falando|neutro|feliz|bravo|surpreso))$")


def destino_do_arquivo(pasta, chave):
    """trecho -> trecho.mp4; cena:c01 -> cenas/c01.png; boca:c01 -> cenas/c01_b.png; narrador:feliz -> narrador/feliz.png."""
    if not CHAVE_OK.match(chave):
        raise Recusado(f"arquivo de montagem com nome inesperado: {chave[:40]}")
    if chave == "trecho":
        return os.path.join(pasta, "trecho.mp4")
    tipo, nome = chave.split(":", 1)
    if tipo == "cena":
        return os.path.join(pasta, "cenas", f"{nome}.png")
    if tipo == "boca":
        return os.path.join(pasta, "cenas", f"{nome}_b.png")
    return os.path.join(pasta, "narrador", f"{nome}.png")


def job_montar(job, tmp):
    import montar
    e = job["entrada"]
    if e.get("modulo") != "animar_historia":
        raise Recusado("job sem modulo animar_historia")
    arquivos = e.get("arquivos") or {}
    if "trecho" not in arquivos:
        raise Recusado("a montagem veio sem o trecho do vídeo")
    for sub in ("cenas", "narrador"):
        os.makedirs(os.path.join(tmp, sub), exist_ok=True)
    for chave, url in arquivos.items():
        baixar(url, destino_do_arquivo(tmp, chave))
    log(f"  {len(arquivos)} arquivos baixados")
    saida = os.path.join(tmp, "video.mp4")
    t0 = time.time()
    try:
        res = montar.montar(e, tmp, saida)
    except montar.Invalido as erro:
        raise Recusado(str(erro))
    problemas = montar.conferir(saida, res["duracao_s"])
    log(f"  montado em {time.time() - t0:.0f}s: {res['cenas']} cenas, {res['duracao_s']} s, conferências: {len(problemas)} problema(s)")
    if problemas:
        raise RuntimeError("conferência do vídeo montado: " + "; ".join(problemas))
    res["video_path"] = subir(job["id"], "video.mp4", saida, "video/mp4")
    res["tamanho_mb"] = round(os.path.getsize(saida) / 1e6, 1)
    return res


# ---------------------------------------------------------------- laço principal
def sinal_de_vida(job_id, parar):
    """A fábrica devolve à fila um job sem notícia há 10 min; avisa a cada 3 min que ainda está trabalhando."""
    while not parar.wait(180):
        try:
            api("progresso", {"job_id": job_id})
        except Exception as e:
            log("sinal de vida falhou:", str(e)[:200])


def main():
    inicio = time.time()
    feitos = 0
    log("tipos:", ",".join(TIPOS))
    while time.time() - inicio < MAX_MIN * 60:
        # um tipo por vez: o site só entrega trabalho quando a lista pedida tem apenas tipos que ele conhece
        job = None
        for tipo in TIPOS:
            job = api("pegar", {"tipos": [tipo]}).get("job")
            if job:
                break
        if not job:
            log("fila vazia")
            break
        log("job", job["id"], job["tipo"])
        t0 = time.time()
        parar = threading.Event()
        threading.Thread(target=sinal_de_vida, args=(job["id"], parar), daemon=True).start()
        with tempfile.TemporaryDirectory() as tmp:
            try:
                if job["tipo"] == "historia_transcrever":
                    res = job_transcrever(job, tmp)
                elif job["tipo"] == "historia_montar":
                    res = job_montar(job, tmp)
                else:
                    raise Recusado(f"tipo de job desconhecido: {job['tipo']}")
                api("concluir", {"job_id": job["id"], "status": "pronto", "resultado": res, "custo_usd": 0})
                log("pronto em", round(time.time() - t0), "s")
            except Recusado as e:
                log("recusado:", e)
                api("concluir", {"job_id": job["id"], "status": "falhou", "erro": str(e)[:900], "definitivo": True, "custo_usd": 0})
            except Exception as e:
                traceback.print_exc()
                api("concluir", {"job_id": job["id"], "status": "falhou", "erro": str(e)[:3900], "custo_usd": 0})
            finally:
                parar.set()
        feitos += 1
    log("fim:", feitos, "job(s)")


if __name__ == "__main__":
    main()
