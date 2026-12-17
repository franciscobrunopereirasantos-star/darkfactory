# Worker de CPU dos "Cortes Animados" (DarkFactory), fase C2: só prepara o vídeo, não corta.
# Pega jobs em /api/public/fabrica/cortes-animados/worker/* (mesmo contrato do Vídeo animado):
#   cortes_preparar       mede a duração real (recusa acima de 60 min), acha trocas de câmera, rostos e
#                         selos fixos (QR/logo) e sobe preparar.json + selos.png para o pedido.
#   transcricao_palavras  transcrição palavra a palavra (parakeet local, CPU) com início e fim de cada palavra;
#                         sobe palavras.json e devolve o texto em linhas [mm:ss–mm:ss] para a escolha dos cortes.
# A escolha dos cortes (Gemini) e a aprovação ficam no app. Cortar e animar são as fases C3/C4.
#
# Uso: python cortes_animados/worker.py           (fila real; precisa FABRICA_URL e FABRICA_WORKER_TOKEN)
#      CA_SIMULADO=<pasta> python ...              (teste local: jobs em <pasta>/jobs/*.json, saídas em <pasta>/saida)
# Base: ferramentas do módulo no PC (cortar.py preparar). Nada de caminho local, chave ou custo aqui.
import json, os, re, subprocess, sys, tempfile, threading, time, traceback, urllib.request, wave
from pathlib import Path

import numpy as np

BASE = os.environ.get("FABRICA_URL", "").rstrip("/")
PREVIA = "https://id-preview--4717c145-2fba-4470-a632-b92b0097b283.lovable.app"
if os.environ.get("FABRICA_URL_PEDIDA", "").rstrip("/") == PREVIA:  # aceite na prévia, antes de publicar
    BASE = PREVIA
TOKEN = os.environ.get("FABRICA_WORKER_TOKEN", "")
MAX_MIN = float(os.environ.get("MAX_MINUTOS", "50"))
SIM = os.environ.get("CA_SIMULADO")
AQUI = Path(__file__).resolve().parent
MODELO_ROSTO = str(AQUI / "modelos" / "face_detection_yunet_2023mar.onnx")
LIMITE_S = 3600  # 60 min
TIPOS = ["cortes_preparar", "transcricao_palavras"]


def log(*a):
    print(time.strftime("%H:%M:%S"), *a, flush=True)


def mmss(t):
    return f"{int(t // 60):02d}:{t % 60:04.1f}"


# ---------------------------------------------------------------- API
def api(acao, corpo):
    if SIM:
        return api_simulada(acao, corpo)
    if not BASE or not TOKEN:
        raise RuntimeError("FABRICA_URL e FABRICA_WORKER_TOKEN precisam estar configurados")
    dados = json.dumps(corpo).encode()
    for tentativa in range(4):
        try:
            req = urllib.request.Request(f"{BASE}/api/public/fabrica/cortes-animados/worker/{acao}", data=dados, method="POST",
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
                "path": f"cortes-animados/PEDIDO/prep/{nome}"}
    if acao == "progresso":
        return {"ok": True}
    if acao == "concluir":
        (pasta / "saida" / (corpo["job_id"] + ".concluido.json")).write_text(json.dumps(corpo, ensure_ascii=False, indent=1), encoding="utf-8")
        return {"ok": True}


def baixar(url, destino):
    if url.startswith("file://") or os.path.exists(url):
        import shutil
        shutil.copy(url.replace("file://", ""), destino)
        return
    for tentativa in range(4):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "DarkFactory-worker"}), timeout=180) as r, open(destino, "wb") as f:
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
    """Pede URL assinada para <pedido>/prep/<nome> e envia o arquivo. Devolve o caminho no storage."""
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


class Recusado(Exception):
    """Pedido que não deve ser tentado de novo (ex.: vídeo acima de 60 min)."""


def sonda(video):
    j = json.loads(sh("ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
                      "stream=width,height:format=duration", "-of", "json", video))
    if not j.get("streams"):
        raise Recusado("o arquivo não tem trilha de vídeo")
    return int(j["streams"][0]["width"]), int(j["streams"][0]["height"]), float(j["format"]["duration"])


# ---------------------------------------------------------------- preparar (igual ao cortar.py preparar, sem transcrição)
def trocas_de_camera(video):
    r = subprocess.run(["ffmpeg", "-hide_banner", "-i", video, "-an", "-sn", "-vf",
                        "scale=256:-2,scdet=threshold=10", "-f", "null", "-"],
                       capture_output=True, text=True, errors="ignore")
    return sorted({round(float(x), 2) for x in re.findall(r"lavfi\.scd\.time: ([\d.]+)", r.stderr)})


def rostos(video, W, H, fps=2):
    import cv2
    w = 480
    h = int(round(w * H / W / 2)) * 2
    det = cv2.FaceDetectorYN.create(MODELO_ROSTO, "", (w, h), .7)
    p = subprocess.Popen(["ffmpeg", "-v", "error", "-i", video, "-an", "-sn", "-vf",
                          f"fps={fps},scale={w}:{h}", "-f", "rawvideo", "-pix_fmt", "bgr24", "-"],
                         stdout=subprocess.PIPE)
    n, i, out = w * h * 3, 0, []
    while True:
        buf = p.stdout.read(n)
        if len(buf) < n:
            break
        _, f = det.detect(np.frombuffer(buf, np.uint8).reshape(h, w, 3))
        caras = []
        if f is not None:
            for r in f:
                x, y, fw, fh = map(float, r[:4])
                if fw / w >= .03:
                    caras.append([round((x + fw / 2) / w, 3), round((y + fh / 2) / h, 3),
                                  round(fw / w, 3), round(fh / h, 3)])
        out.append([round(i / fps, 2), caras])
        i += 1
    p.wait()
    return out


SW, SH = 384, 216  # resolução da análise de selos


def _bordas(f):
    import cv2
    return cv2.Canny(f, 60, 150) > 0


def selos(video, png):
    """Sobreposições fixas da fonte (QR de patrocínio, logo, placar): bordas paradas em quase todas as câmeras."""
    import cv2
    p = subprocess.Popen(["ffmpeg", "-v", "error", "-skip_frame", "nokey", "-i", video, "-an", "-sn", "-vf",
                          f"scale={SW}:{SH},format=gray", "-fps_mode", "vfr", "-f", "rawvideo", "-"],
                         stdout=subprocess.PIPE)
    E, T = [], []
    while True:
        b = p.stdout.read(SW * SH)
        if len(b) < SW * SH:
            break
        f = np.frombuffer(b, np.uint8).reshape(SH, SW)
        E.append(np.packbits(_bordas(f)))
        T.append(cv2.resize(f, (32, 18), interpolation=cv2.INTER_AREA).ravel())
    p.wait()
    caixas = []
    mask = np.zeros((SH, SW), bool)
    if len(T) >= 40:
        T = np.float32(T)
        k = min(10, len(T) // 20)
        _, lab, _ = cv2.kmeans(T, k, None, (cv2.TERM_CRITERIA_EPS + cv2.TERM_CRITERIA_MAX_ITER, 50, .5),
                               5, cv2.KMEANS_PP_CENTERS)
        lab = lab.ravel()
        cent = np.float32([T[lab == c].mean(0) if (lab == c).any() else np.zeros(T.shape[1]) for c in range(k)])
        cam = list(range(k))
        for a in range(k):
            for b in range(a):
                if np.abs(cent[a] - cent[b]).mean() < 20:
                    cam = [cam[b] if x == cam[a] else x for x in cam]
                    break
        lab = np.array([cam[x] for x in lab])
        cnt, grandes = np.zeros((SH, SW)), 0
        for c in sorted(set(cam)):
            idx = np.nonzero(lab == c)[0]
            if len(idx) < len(T) * .04:
                continue
            grandes += 1
            pc = np.zeros((SH, SW))
            for i in idx:
                pc += np.unpackbits(E[i])[:SW * SH].reshape(SH, SW)
            cnt += pc / len(idx) > .25
        if grandes >= 3:
            mask = cnt >= max(3, grandes * .8)
            dens = cv2.blur(mask.astype(np.float32), (9, 9)) > .2
            n, rot, st, _ = cv2.connectedComponentsWithStats(cv2.dilate(dens.astype(np.uint8), np.ones((5, 5))))
            for j in range(1, n):
                x, y, w, h, area = st[j]
                if area >= SW * SH * .004:
                    caixas.append([x, y, x + w, y + h])
            mask &= np.isin(rot, [j for j in range(1, n) if st[j][4] >= SW * SH * .004])
    cv2.imwrite(png, (mask * 255).astype(np.uint8))
    return [[round(a / SW, 4), round(b / SH, 4), round(c / SW, 4), round(d / SH, 4)] for a, b, c, d in caixas]


def job_preparar(job, tmp):
    e = job["entrada"]
    video = os.path.join(tmp, "original")
    baixar(e["video_url"], video)
    W, H, dur = sonda(video)
    log(f"  {W}x{H}, {mmss(dur)}")
    if dur > LIMITE_S + 1:
        raise Recusado(f"o vídeo tem {mmss(dur)} e o limite é 60 min; corte antes de enviar")
    if dur < 20:
        raise Recusado(f"o vídeo tem só {dur:.0f} s; precisa de pelo menos 20 s para um corte")
    t0 = time.time()
    cenas = trocas_de_camera(video)
    log(f"  {len(cenas)} troca(s) de câmera em {time.time() - t0:.0f}s")
    t0 = time.time()
    rost = rostos(video, W, H)
    com_rosto = sum(1 for _, c in rost if c)
    log(f"  rostos: {com_rosto}/{len(rost)} amostras com rosto em {time.time() - t0:.0f}s")
    t0 = time.time()
    png = os.path.join(tmp, "selos.png")
    caixas = selos(video, png)
    log(f"  {len(caixas)} selo(s) em {time.time() - t0:.0f}s")
    prep = {"largura": W, "altura": H, "duracao": round(dur, 2), "cenas": cenas, "rostos": rost, "selos": caixas}
    fj = os.path.join(tmp, "preparar.json")
    json.dump(prep, open(fj, "w"))
    avisos = []
    if W / H < .8:
        avisos.append("o vídeo já é vertical: os cortes usam o quadro inteiro, sem enquadrar por rosto")
    if rost and com_rosto / len(rost) < .15:
        avisos.append("quase nenhum rosto encontrado: os cortes vão usar o quadro inteiro com fundo desfocado")
    return {
        "duracao_s": round(dur, 2), "largura": W, "altura": H,
        "trocas_de_camera": len(cenas), "amostras_com_rosto": com_rosto, "amostras": len(rost), "selos": caixas,
        "preparar_path": subir(job["id"], "preparar.json", fj, "application/json"),
        "selos_path": subir(job["id"], "selos.png", png, "image/png"),
        "avisos": avisos,
    }


# ---------------------------------------------------------------- transcrição (parakeet local, CPU), igual ao cortar.py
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
    """Linhas [mm:ss.s–mm:ss.s] fala, como o transcricao.txt do PC (entrada das regras-cortes.md)."""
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


def job_transcricao(job, tmp):
    e = job["entrada"]
    video = os.path.join(tmp, "original")
    baixar(e["video_url"], video)
    dur = float(sh("ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", video).strip())
    if dur > LIMITE_S + 1:
        raise Recusado(f"o vídeo tem {mmss(dur)} e o limite é 60 min")
    wav = os.path.join(tmp, "a16.wav")
    sh("ffmpeg", "-y", "-loglevel", "error", "-i", video, "-vn", "-ac", "1", "-ar", "16000", wav)
    t0 = time.time()
    pal = transcrever(wav)
    if not pal:
        raise Recusado("nenhuma fala reconhecida no vídeo")
    log(f"  {len(pal)} palavras em {time.time() - t0:.0f}s")
    fj = os.path.join(tmp, "palavras.json")
    json.dump(pal, open(fj, "w", encoding="utf-8"), ensure_ascii=False)
    texto = texto_para_ia(pal)
    ft = os.path.join(tmp, "transcricao.txt")
    open(ft, "w", encoding="utf-8").write(texto)
    return {
        "duracao_s": round(dur, 2), "palavras": len(pal),
        "palavras_path": subir(job["id"], "palavras.json", fj, "application/json"),
        "transcricao_path": subir(job["id"], "transcricao.txt", ft, "text/plain; charset=utf-8"),
        "transcricao_texto": texto,
    }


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
    while time.time() - inicio < MAX_MIN * 60:
        r = api("pegar", {"tipos": TIPOS})
        job = r.get("job")
        if not job:
            log("fila vazia")
            break
        log("job", job["id"], job["tipo"])
        t0 = time.time()
        parar = threading.Event()
        threading.Thread(target=sinal_de_vida, args=(job["id"], parar), daemon=True).start()
        with tempfile.TemporaryDirectory() as tmp:
            try:
                res = job_preparar(job, tmp) if job["tipo"] == "cortes_preparar" else job_transcricao(job, tmp)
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
