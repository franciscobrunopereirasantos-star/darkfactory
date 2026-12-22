# Worker de CPU dos "Cortes Animados" (DarkFactory), fase C2: só prepara o vídeo, não corta.
# Pega jobs em /api/public/fabrica/cortes-animados/worker/* (mesmo contrato do Vídeo animado):
#   cortes_preparar       mede a duração real (recusa acima de 60 min), acha trocas de câmera, rostos e
#                         selos fixos (QR/logo) e sobe preparar.json + selos.png para o pedido.
#   cortes_cortar         (C3) corta UM corte aprovado: 1080x1920, legenda amarela palavra a palavra com as correções,
#                         texto de tela nos 2,5 s iniciais, enquadramento por rosto, selos apagados; sobe corte-NN.mp4.
#   transcricao_palavras  transcrição palavra a palavra (parakeet local, CPU) com início e fim de cada palavra;
#                         sobe palavras.json e devolve o texto em linhas [mm:ss–mm:ss] para a escolha dos cortes.
#   cortes_montar_animado (C4) monta o corte animado (Papel recortado) a partir do roteiro de cenas aprovado:
#                         pessoa recortada, papel, legenda e curvas de movimento (animar/montar.py) e render
#                         sem tela do HyperFrames; sobe corte-NN-animado.mp4.
# A escolha dos cortes e o roteiro de cenas (IA de texto) e as aprovações ficam no app.
#
# Uso: python cortes_animados/worker.py           (fila real; precisa FABRICA_URL e FABRICA_WORKER_TOKEN)
#      CA_SIMULADO=<pasta> python ...              (teste local: jobs em <pasta>/jobs/*.json, saídas em <pasta>/saida)
# Base: ferramentas do módulo no PC (cortar.py preparar). Nada de caminho local, chave ou custo aqui.
import json, math, os, re, subprocess, sys, tempfile, threading, time, traceback, urllib.request, wave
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
TIPOS = ["cortes_preparar", "transcricao_palavras", "cortes_cortar", "cortes_montar_animado"]
ANIMAR = AQUI / "animar"  # kit.py + montar.py (estilo Papel recortado) e o modelo do projeto HyperFrames
HYPERFRAMES = "hyperframes@0.10.23"
FONTES = AQUI / "fontes"
FONTE = "Archivo Black"  # fonte livre (OFL) parecida com Arial Black, que não pode ir para o repositório
LW, LH = 1080, 1920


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


def legenda_queimada(video, W, H, dur, ini=0):
    """Legenda já gravada: letra clara ou, se não houver, letra escura numa caixa clara (ver _legenda_gravada)."""
    return _legenda_gravada(video, W, H, dur, ini, False) or _legenda_gravada(video, W, H, dur, ini, True)


def _legenda_gravada(video, W, H, dur, ini, escura):
    """Legenda já gravada no vídeo (repost): linhas de texto que aparecem na mesma faixa em muitos quadros
    e mudam de conteúdo. Logotipo ou título parado não conta, mesmo com o fundo mexendo atrás dele: o que se compara
    entre quadros é o desenho das letras. Devolve {"faixa": [y0, y1] em fração, "frac": ...} ou None."""
    import cv2
    LW_, LH_ = 320, max(2, int(round(320 * H / W / 2)) * 2)
    fps = min(2.0 if dur < 100 else 1.0, 240 / max(dur, 1))
    p = subprocess.Popen(["ffmpeg", "-v", "error", "-ss", f"{ini:.3f}", "-t", f"{dur:.3f}", "-i", video, "-an", "-sn", "-vf",
                          f"fps={fps:.4f},scale={LW_}:{LH_}", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"], stdout=subprocess.PIPE)
    caixas, letras = [], []
    kt = cv2.getStructuringElement(cv2.MORPH_RECT, (9, 9))  # traço de letra é mais fino que isso
    kx = cv2.getStructuringElement(cv2.MORPH_RECT, (max(9, LW_ // 18), 3))
    while True:
        b = p.stdout.read(LW_ * LH_ * 3)
        if len(b) < LW_ * LH_ * 3:
            break
        claro = np.frombuffer(b, np.uint8).reshape(LH_, LW_, 3).max(axis=2)  # amarelo conta tanto quanto branco
        if escura:
            traco = (cv2.morphologyEx(claro, cv2.MORPH_BLACKHAT, kt) > 90) & (cv2.morphologyEx(claro, cv2.MORPH_CLOSE, kt) > 190)
        else:
            traco = (cv2.morphologyEx(claro, cv2.MORPH_TOPHAT, kt) > 60) & (claro > 140)
        traco = traco.astype(np.uint8)
        bw = cv2.morphologyEx(traco, cv2.MORPH_CLOSE, kx)
        n, _, st, _ = cv2.connectedComponentsWithStats(bw)
        achadas = []
        for j in range(1, n):
            x, y, w, h, area = st[j]
            if .12 * LW_ <= w <= .95 * LW_ and .012 * LH_ <= h <= .09 * LH_ and abs((x + w / 2) / LW_ - .5) < .2 \
                    and area > .45 * w * h and .2 * LH_ < y + h / 2 < .97 * LH_:
                achadas.append((y, y + h))
        caixas.append(achadas)
        letras.append(traco.astype(bool))
    p.wait()
    n = len(letras)
    if n < 10:
        return None
    melhor = None
    for c in range(10, 97, 2):  # faixas de 6% da altura, passo de 2%
        y0, y1 = (c - 3) / 100 * LH_, (c + 3) / 100 * LH_
        com = [i for i, cx in enumerate(caixas) if any(y0 <= (a + b) / 2 < y1 for a, b in cx)]
        frac = len(com) / n
        if frac < .25 or (melhor and frac <= melhor["frac"]):
            continue
        ya, yb = int(y0), int(y1)
        # letras iguais em quadros distantes = logotipo; diferentes = legenda
        passo = max(1, len(com) // 4)
        igual = [(letras[i][ya:yb] & letras[j][ya:yb]).sum() / max(1, (letras[i][ya:yb] | letras[j][ya:yb]).sum())
                 for i, j in zip(com, com[passo:])]
        if igual and np.median(igual) < .4:
            # a altura de verdade das linhas (a legenda pode ter duas), e não só a faixa de busca
            ys = [q for i in com for q in caixas[i] if y0 - .05 * LH_ <= (q[0] + q[1]) / 2 < y1 + .05 * LH_]
            melhor = {"faixa": [round(max(0, float(np.percentile([q[0] for q in ys], 3)) / LH_ - .008), 3),
                                round(min(1, float(np.percentile([q[1] for q in ys], 97)) / LH_ + .008), 3)], "frac": round(frac, 2)}
    return melhor


NUM_RE = re.compile(r"(\d+(?:[.,]\d+)?)\s*(%|[A-Za-zÀ-ÿ]+)?")


UNIDADE_RE = re.compile(r"^(%|[a-zà-ÿ]{2,})$")


def _ler_tesseract(img_path, lang):
    r = subprocess.run(["tesseract", img_path, "stdout", "--psm", "6", "-l", lang], capture_output=True, text=True, errors="replace")
    achados = []
    for m in NUM_RE.finditer(r.stdout or ""):
        t = m.group(1)
        v = float(t.replace(".", "").replace(",", ".")) if "," in t else float(t.replace(".", ""))
        u = (m.group(2) or "").lower()
        achados.append((int(v) if v == int(v) else v, u if UNIDADE_RE.match(u) else ""))
    return achados


def _variantes_ocr(rgb, claro, kt):
    """Imagens para o tesseract (letra preta em fundo branco): o miolo das letras com contorno escuro (o estilo mais
    comum de legenda gravada, inclusive letra amarela em fundo amarelo), letra clara isolada, letra escura em caixa
    clara e o cinza puro."""
    import cv2
    escuro = (claro < 60).astype(np.uint8) * 255
    if .004 < escuro.mean() / 255 < .6:
        miolo = 255 - escuro  # o que não é contorno; tira o que encosta na borda: sobra o miolo cercado pelo contorno
        h, w = miolo.shape
        mask = np.zeros((h + 2, w + 2), np.uint8)
        for x in range(0, w, 5):
            for y in (0, h - 1):
                if miolo[y, x]:
                    cv2.floodFill(miolo, mask, (x, y), 0)
        for y in range(0, h, 5):
            for x in (0, w - 1):
                if miolo[y, x]:
                    cv2.floodFill(miolo, mask, (x, y), 0)
        if miolo.mean() / 255 > .003:
            yield "m", 255 - miolo
    clara = (cv2.morphologyEx(claro, cv2.MORPH_TOPHAT, kt) > 60) & (claro > 150)
    if clara.mean() > .004:
        yield "c", np.where(clara, 0, 255).astype(np.uint8)
    esc = (cv2.morphologyEx(claro, cv2.MORPH_BLACKHAT, kt) > 90) & (cv2.morphologyEx(claro, cv2.MORPH_CLOSE, kt) > 190)
    if esc.mean() > .004:
        yield "e", np.where(esc, 0, 255).astype(np.uint8)
    yield "g", cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)


def numeros_legenda(video, W, H, ini, dur, faixa=None):
    """Números escritos na legenda já gravada (OCR com tesseract), para conferir o número falado.
    Lê só a faixa da legenda (medida no próprio trecho quando o preparar não mediu), 3 quadros/s, com a letra isolada
    (texto claro com contorno, ou texto escuro em caixa clara) e ampliada. Uma leitura só vale se o mesmo número com a
    mesma unidade aparecer em 2 quadros seguidos. Devolve [{"t", "valor", "unidade"}] ou None sem tesseract.
    Só números e a palavra logo depois: nenhum texto da legenda vai para o log."""
    import shutil as _sh
    import cv2
    if not _sh.which("tesseract"):
        return None
    if not faixa:
        faixa = (legenda_queimada(video, W, H, dur, ini) or {}).get("faixa")
    if not faixa:  # sem legenda gravada medida: não há o que ler (a faixa fixa lia números do cenário)
        return []
    y0, y1 = max(0, faixa[0] - .015), min(1, faixa[1] + .015)
    yy, hh = int(y0 * H) // 2 * 2, max(8, int((y1 - y0) * H) // 2 * 2)
    LW_ = 1200
    LH_ = max(8, int(round(LW_ * hh / W / 2)) * 2)
    p = subprocess.Popen(["ffmpeg", "-v", "error", "-ss", f"{ini:.3f}", "-t", f"{dur:.3f}", "-i", video, "-an", "-sn", "-vf",
                          f"fps=3,crop={W}:{hh}:0:{yy},scale={LW_}:{LH_}", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
                         stdout=subprocess.PIPE)
    lang = "por" if "por" in subprocess.run(["tesseract", "--list-langs"], capture_output=True, text=True).stdout.split() else "eng"
    pasta = tempfile.mkdtemp()
    kt = cv2.getStructuringElement(cv2.MORPH_RECT, (25, 25))
    leituras, i = [], 0  # [(t, {(valor, unidade)})]
    while True:
        b = p.stdout.read(LW_ * LH_ * 3)
        if len(b) < LW_ * LH_ * 3:
            break
        rgb = np.frombuffer(b, np.uint8).reshape(LH_, LW_, 3)
        claro = rgb.max(axis=2)
        vistos = set()
        for jeito, img in _variantes_ocr(rgb, claro, kt):
            img = cv2.copyMakeBorder(img, 20, 20, 20, 20, cv2.BORDER_CONSTANT, value=255)
            arq = os.path.join(pasta, f"q{i}{jeito}.png")
            cv2.imwrite(arq, img)
            vistos.update(_ler_tesseract(arq, lang))
            os.remove(arq)
        leituras.append((i / 3, vistos))
        i += 1
    p.wait()
    _sh.rmtree(pasta, ignore_errors=True)
    out, ultimo = [], {}
    for k, (t, vs) in enumerate(leituras):
        prox = leituras[k + 1][1] if k + 1 < len(leituras) else set()
        for v, u in sorted(vs & prox, key=str):  # confirmado em 2 quadros seguidos
            if (v, u) in ultimo and t - ultimo[(v, u)] <= 1:
                ultimo[(v, u)] = t
                continue
            ultimo[(v, u)] = t
            out.append({"t": round(t, 2), "valor": v, "unidade": u})
    return out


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
    t0 = time.time()
    leg = legenda_queimada(video, W, H, dur)
    log(f"  legenda gravada: {'sim' if leg else 'não'} em {time.time() - t0:.0f}s")
    prep = {"largura": W, "altura": H, "duracao": round(dur, 2), "cenas": cenas, "rostos": rost, "selos": caixas,
            "legenda_queimada": leg}
    fj = os.path.join(tmp, "preparar.json")
    json.dump(prep, open(fj, "w"))
    avisos = []
    if W / H < .8:
        avisos.append("o vídeo já é vertical: os cortes usam o quadro inteiro, sem enquadrar por rosto")
    if rost and com_rosto / len(rost) < .15:
        avisos.append("quase nenhum rosto encontrado: os cortes vão usar o quadro inteiro com fundo desfocado")
    if leg:
        avisos.append("o vídeo já parece ter legenda gravada no quadro: os cortes podem sair com duas legendas; "
                      "dá para marcar 'não pôr nossa legenda'")
    return {
        "legenda_queimada": leg,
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


# ---------------------------------------------------------------- cortar (C3), igual ao cortar.py cortar do PC
def selos_presentes(video, ini, dur, mascara_png, caixas, fps=2):
    """Para cada caixa, os intervalos (relativos ao corte) em que o selo está na tela."""
    import cv2
    if not caixas:
        return []
    mask = cv2.imread(mascara_png, cv2.IMREAD_GRAYSCALE) > 0
    p = subprocess.Popen(['ffmpeg', '-v', 'error', '-ss', f'{ini:.3f}', '-t', f'{dur:.3f}', '-i', video, '-an', '-vf',
                          f'fps={fps},scale={SW}:{SH},format=gray', '-f', 'rawvideo', '-'], stdout=subprocess.PIPE)
    regs = []
    for x0, y0, x1, y1 in caixas:
        a, b, c, d = int(x0 * SW), int(y0 * SH), int(x1 * SW), int(y1 * SH)
        regs.append((a, b, c, d, mask[b:d, a:c]))
    bs = [[] for _ in caixas]
    while True:
        buf = p.stdout.read(SW * SH)
        if len(buf) < SW * SH:
            break
        e = _bordas(np.frombuffer(buf, np.uint8).reshape(SH, SW))
        for k, (a, b, c, d, m) in enumerate(regs):
            bs[k].append(e[b:d, a:c])
    p.wait()
    vis = []
    for (a, b, c, d, m), es in zip(regs, bs):
        if not es:
            vis.append([])
            continue
        es = np.array(es)
        # 1) bate com o desenho do selo achado no vídeo todo
        tot = max(m.sum(), 1)
        v1 = (es & m).sum(axis=(1, 2)) / tot > .3
        # 2) outro selo no mesmo lugar: bordas que ficam iguais ao longo do corte (cenário muda com a câmera)
        molde = es.mean(axis=0) >= .7
        mt = molde.sum()
        v2 = (es & molde).sum(axis=(1, 2)) / max(mt, 1) > .6 if mt > molde.size * .08 else np.zeros(len(es), bool)
        vis.append(list(v1 | v2))
    out = []
    for k, v in enumerate(vis):
        iv = []
        for j, on in enumerate(v):
            t = j / fps
            if on:
                if iv and t - .5 - iv[-1][1] < 1.01:
                    iv[-1][1] = t + 1
                else:
                    iv.append([max(t - .5, 0), t + 1])
        out.append(iv)
    return out

def _norm(w):
    return re.sub(r'[^\wÀ-ÿ]+', '', w.lower())

def corrigir(pal, regras):
    """Troca palavras (ou sequências) que a transcrição errou; mantém tempos e pontuação final."""
    if not regras:
        return pal, 0
    out, i, n = [], 0, 0
    nz = [_norm(p[0]) for p in pal]
    while i < len(pal):
        for chave, novo in regras:
            k = len(chave)
            if tuple(nz[i:i + k]) == chave:
                fim = re.search(r'[.,;:!?…]+$', pal[i + k - 1][0])
                a, b = pal[i][1], pal[i + k - 1][2]
                ws = novo.split()  # uma palavra por item, tempo dividido por igual (legenda e Animar contam palavras)
                for j, w in enumerate(ws):
                    out.append([w + (fim.group() if fim and j == len(ws) - 1 else ''),
                                round(a + (b - a) * j / len(ws), 3), round(a + (b - a) * (j + 1) / len(ws), 3)])
                i += k
                n += 1
                break
        else:
            out.append(pal[i])
            i += 1
    return out, n

def grupos_de_rosto(amostras):
    pts = sorted((c for cs in amostras for c in cs), key=lambda c: c[0])
    if not pts:
        return []
    gs = [[pts[0]]]
    for c in pts[1:]:
        (gs.append([c]) if c[0] - gs[-1][-1][0] > .12 else gs[-1].append(c))
    n = max(len(amostras), 1)
    out = []
    for g in gs:
        a = np.array(g)
        out.append({'freq': min(len(g) / n, 1), 'cx': float(np.median(a[:, 0])),
                    'cy': float(np.median(a[:, 1])), 'tam': float(np.median(a[:, 3]))})
    return sorted(out, key=lambda g: -g['freq'] * g['tam'])


def enquadrar(amostras, W, H):
    if W / H < .8:
        return {'tipo': 'inteiro'}
    gs = grupos_de_rosto(amostras)
    fortes = [g for g in gs if g['freq'] >= .35]
    cw = H * 9 / 16
    if len(fortes) >= 2:
        a, b = sorted(fortes[:2], key=lambda g: g['cx'])
        if (b['cx'] - a['cx']) * W < cw * .75:  # cabem os dois num quadro só
            return {'tipo': 'um', 'cx': (a['cx'] + b['cx']) / 2}
        return {'tipo': 'dois', 'rostos': [a, b]}
    if fortes:
        return {'tipo': 'um', 'cx': fortes[0]['cx']}
    if gs and gs[0]['freq'] >= .15:
        return {'tipo': 'um', 'cx': gs[0]['cx']}
    return {'tipo': 'fundo'}


def filtro_segmento(k, a, b, lay, W, H, ent='[0:v]'):
    base = f'{ent}trim={a:.3f}:{b:.3f},setpts=PTS-STARTPTS'
    if lay['tipo'] == 'inteiro':
        return f'{base},scale={LW}:{LH}:force_original_aspect_ratio=decrease,pad={LW}:{LH}:(ow-iw)/2:(oh-ih)/2,setsar=1[v{k}]'
    if lay['tipo'] == 'fundo':
        return (f'{base},split[f{k}a][f{k}b];[f{k}a]scale={LW}:{LH}:force_original_aspect_ratio=increase,'
                f'crop={LW}:{LH},boxblur=24:2,eq=brightness=-0.08[f{k}bg];[f{k}b]scale={LW}:-2[f{k}fg];'
                f'[f{k}bg][f{k}fg]overlay=0:(H-h)/2,setsar=1[v{k}]')
    if lay['tipo'] == 'um':
        cw = int(H * 9 / 16) // 2 * 2
        x = int(min(max(lay['cx'] * W - cw / 2, 0), W - cw)) // 2 * 2
        return f'{base},crop={cw}:{H}:{x}:0,scale={LW}:{LH},setsar=1[v{k}]'
    # dois: um em cima, outro embaixo (1080x960 cada)
    partes = []
    for j, r in enumerate(lay['rostos']):
        ch = min(H, max(H * .5, r['tam'] * H * 3.4))
        cw = min(W / 2, ch * 9 / 8)
        ch = cw * 8 / 9
        x = min(max(r['cx'] * W - cw / 2, 0), W - cw)
        y = min(max(r['cy'] * H - ch * .42, 0), H - ch)
        partes.append(f'[d{k}{j}]crop={int(cw)//2*2}:{int(ch)//2*2}:{int(x)//2*2}:{int(y)//2*2},scale={LW}:{LH//2},setsar=1[d{k}{j}o]')
    return f'{base},split[d{k}0][d{k}1];' + ';'.join(partes) + f';[d{k}0o][d{k}1o]vstack[v{k}]'


def segmentos(ini, fim, cenas, rost, W, H):
    cortes = [ini] + [t for t in cenas if ini + .3 < t < fim - .3] + [fim]
    segs = []
    for a, b in zip(cortes, cortes[1:]):
        am = [c for t, c in rost if a <= t < b]
        if not am:
            meio = (a + b) / 2
            am = [min(rost, key=lambda r: abs(r[0] - meio))[1]] if rost else []
        segs.append([a, b, enquadrar(am, W, H)])
    # junta vizinhos iguais
    out = []
    for s in segs:
        if out and mesmo(out[-1][2], s[2], W):
            out[-1][1] = s[1]
        else:
            out.append(s)
    return out


def mesmo(l1, l2, W):
    if l1['tipo'] != l2['tipo']:
        return False
    if l1['tipo'] == 'um':
        return abs(l1['cx'] - l2['cx']) * W < 40
    if l1['tipo'] == 'dois':
        return all(abs(p['cx'] - q['cx']) < .03 for p, q in zip(l1['rostos'], l2['rostos']))
    return True

def ts(t):
    t = max(t, 0)
    return f'{int(t // 3600)}:{int(t % 3600 // 60):02d}:{t % 60:05.2f}'


def limpar(w):
    return re.sub(r'[.,;:]+$', '', w).upper()


def legenda_ass(pal, segs, texto_tela, saida):
    def y_em(t):
        for a, b, lay in segs:
            if a <= t < b:
                return 960 if lay['tipo'] == 'dois' else 1400
        return 1400
    cab = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {LW}
PlayResY: {LH}
WrapStyle: 0

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Leg,{FONTE},80,&H00FFFFFF,&H00FFFFFF,&H00000000,&H64000000,0,0,0,0,100,100,0,0,1,7,3,5,60,60,0,1
Style: Tela,{FONTE},72,&H00000000,&H00000000,&H0000E5FF,&H00000000,0,0,0,0,100,100,0,0,3,18,0,8,80,80,150,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    ev = []
    if texto_tela:
        ev.append(f'Dialogue: 1,{ts(0)},{ts(2.6)},Tela,,0,0,0,,{{\\fad(0,200)}}{texto_tela.upper()}')
    grupos, cur = [], []
    for i, p in enumerate(pal):
        cur.append(p)
        pausa = pal[i + 1][1] - p[2] if i + 1 < len(pal) else 9
        if len(cur) >= 3 or p[0][-1:] in '.,?!;:' or pausa > .45 or p[2] - cur[0][1] > 1.4:
            grupos.append(cur)
            cur = []
    if cur:
        grupos.append(cur)
    for gi, g in enumerate(grupos):
        fim_g = g[-1][2] + .25
        if gi + 1 < len(grupos):
            fim_g = min(fim_g, grupos[gi + 1][0][1])
        y = y_em(g[0][1])
        for j, p in enumerate(g):
            a = g[0][1] if j == 0 else p[1]
            b = g[j + 1][1] if j + 1 < len(g) else fim_g
            txt = ' '.join(('{\\c&H00E5FF&}' + limpar(q[0]) + '{\\c&HFFFFFF&}') if q is p else limpar(q[0]) for q in g)
            pop = '\\fscx85\\fscy85\\t(0,90,\\fscx100\\fscy100)' if j == 0 else ''
            ev.append(f'Dialogue: 0,{ts(a)},{ts(b)},Leg,,0,0,0,,{{\\an5\\pos(540,{y}){pop}}}{txt}')
    open(saida, 'w', encoding='utf-8').write(cab + '\n'.join(ev) + '\n')

def _fim_de_frase(w):
    return w.rstrip('"\')»”').endswith(('.', '?', '!', '…'))


def ajustar(ini, fim, pal):
    """Fim = fim da última palavra que termina até o ponto pedido (+0,25 s), nunca a palavra seguinte.
    Tolerância de 0,3 s só para a palavra que fecha frase (pontuação final) e para a que abre frase no início."""
    def entra_ini(i, p):
        if p[1] >= ini:
            return True
        return p[1] >= ini - .3 and (i == 0 or _fim_de_frase(pal[i - 1][0]))

    def entra_fim(p):
        return p[2] <= fim + .05 or (p[2] <= fim + .3 and _fim_de_frase(p[0]))

    dentro = [i for i, p in enumerate(pal) if entra_ini(i, p) and entra_fim(p)]
    if not dentro:
        return ini, fim, []
    i0, i1 = dentro[0], dentro[-1]
    a = max(pal[i0][1] - .12, pal[i0 - 1][2] if i0 else 0)
    b = pal[i1][2] + .25
    if i1 + 1 < len(pal):
        b = min(b, pal[i1 + 1][1] - .03)
    return a, b, pal[i0:i1 + 1]


def nome_do_corte(job):
    """corte-NN; no corte refeito ("Corrigir fala") usa o sufixo do próprio job, para não gravar por cima do corte anterior."""
    e = job["entrada"]
    n = int(e["ordem"])
    return f"corte-{n:02d}-{job['id'][:8]}" if e.get("fala_corrigida") else f"corte-{n:02d}"


def job_cortar(job, tmp):
    e = job["entrada"]
    nome = nome_do_corte(job)
    video = os.path.join(tmp, "original")
    baixar(e["video_url"], video)
    fprep, fpal, fsel = (os.path.join(tmp, x) for x in ("preparar.json", "palavras.json", "selos.png"))
    baixar(e["preparar_url"], fprep)
    baixar(e["palavras_url"], fpal)
    prep = json.load(open(fprep))
    pal = json.load(open(fpal, encoding="utf-8"))
    regras = sorted(((tuple(_norm(x) for x in k.split()), v) for k, v in (e.get("correcoes") or {}).items()
                     if not str(k).startswith("_") and str(v).strip()), key=lambda r: -len(r[0]))
    pal, ntroc = corrigir(pal, regras)
    W, H, _ = sonda(video)
    sel = prep.get("selos") or []
    if sel:
        baixar(e["selos_url"], fsel)
    ini, fim, ps = ajustar(float(e["ini"]), float(e["fim"]), pal)
    dur = fim - ini
    if not ps or dur < 5:
        raise Recusado("o trecho escolhido não tem fala reconhecida")
    rel = [[p[0], round(p[1] - ini, 2), round(p[2] - ini, 2)] for p in ps]
    segs = segmentos(ini, fim, prep.get("cenas") or [], prep.get("rostos") or [], W, H)
    segs_rel = [[a - ini, b - ini, l] for a, b, l in segs]
    ass = os.path.join(tmp, nome + ".ass")
    legenda_ass([] if e.get("sem_legenda") else rel, segs_rel, (e.get("texto_tela") or "").strip(), ass)
    k_seg = len(segs_rel)
    pres = selos_presentes(video, ini, dur, fsel, sel) if sel else []
    pre, ent = [], "[0:v]"
    for k, ((x0, y0, x1, y1), iv) in enumerate(zip(sel, pres)):
        if not iv:
            continue
        pad = .01
        bx, by = int(max(x0 - pad, 0) * W) // 2 * 2, int(max(y0 - pad, 0) * H) // 2 * 2
        bw, bh = int(min(x1 + pad, 1) * W) // 2 * 2 - bx, int(min(y1 + pad, 1) * H) // 2 * 2 - by
        quando = "+".join(f"between(t,{a:.2f},{b:.2f})" for a, b in iv)
        bx, by = max(bx, 2), max(by, 2)
        bw, bh = min(bw, W - bx - 2), min(bh, H - by - 2)
        pre.append(f"{ent}delogo=x={bx}:y={by}:w={bw}:h={bh}:enable='{quando}'[sl{k}]")
        ent = f"[sl{k}]"
    if pre:
        pre.append(f"{ent}split={k_seg}" + "".join(f"[e{k}]" for k in range(k_seg)) if k_seg > 1 else f"{ent}null[e0]")
        entradas = [f"[e{k}]" for k in range(k_seg)]
    else:
        entradas = ["[0:v]"] * k_seg
    partes = pre + [filtro_segmento(k, a, b, l, W, H, entradas[k]) for k, (a, b, l) in enumerate(segs_rel)]
    fc = ";".join(partes) + ";" + "".join(f"[v{k}]" for k in range(k_seg)) + \
        f"concat=n={k_seg}:v=1:a=0,fps=30,subtitles={nome}.ass:fontsdir={FONTES.as_posix()}[vo]"
    open(os.path.join(tmp, nome + ".filtro.txt"), "w", encoding="utf-8").write(fc)
    resto = ["-map", "[vo]", "-map", "0:a:0",
             "-c:v", "libx264", "-preset", "veryfast", "-crf", "23", "-maxrate", "8M", "-bufsize", "16M", "-pix_fmt", "yuv420p",
             "-c:a", "aac", "-b:a", "160k", "-af", "afade=t=in:d=0.04", "-movflags", "+faststart", nome + ".mp4"]
    base = ["ffmpeg", "-v", "error", "-y", "-ss", f"{ini:.3f}", "-t", f"{dur:.3f}", "-i", video]
    r = subprocess.run(base + ["-/filter_complex", nome + ".filtro.txt"] + resto, cwd=tmp, capture_output=True, text=True, errors="replace")
    if r.returncode and "filter_complex" in r.stderr:  # ffmpeg antigo (antes da 7)
        r = subprocess.run(base + ["-filter_complex_script", nome + ".filtro.txt"] + resto, cwd=tmp, capture_output=True, text=True, errors="replace")
    if r.returncode:
        raise RuntimeError(f"ffmpeg falhou no corte: {r.stderr[-800:]}")
    mp4 = os.path.join(tmp, nome + ".mp4")
    sh("ffmpeg", "-v", "error", "-y", "-ss", "1.2", "-i", mp4, "-frames:v", "1", "-vf", "scale=360:-2", os.path.join(tmp, nome + ".jpg"))
    fp = os.path.join(tmp, nome + "-palavras.json")
    json.dump(rel, open(fp, "w", encoding="utf-8"), ensure_ascii=False)
    # conferência mínima: tamanho do quadro e duração
    w2, h2, d2 = sonda(mp4)
    if (w2, h2) != (LW, LH) or abs(d2 - dur) > .6:
        raise RuntimeError(f"corte saiu {w2}x{h2} com {d2:.1f}s; esperado {LW}x{LH} com {dur:.1f}s")
    t0 = time.time()
    try:
        nums = numeros_legenda(video, W, H, ini, dur, (prep.get("legenda_queimada") or {}).get("faixa"))
    except Exception as er:  # o OCR é só uma conferência extra: nunca derruba o corte
        log(f"  {nome}: OCR dos números falhou ({type(er).__name__})")
        nums = None
    if nums is not None:
        log(f"  {nome}: {len(nums)} número(s) na legenda gravada em {time.time() - t0:.0f}s")
    tipos = sorted({l["tipo"] for _, _, l in segs})
    apagados = sum(len(iv) > 0 for iv in pres)
    log(f"  {nome}: {mmss(ini)}–{mmss(fim)} ({dur:.0f} s), {len(segs)} plano(s) {tipos}, {ntroc} correção(ões), {apagados} selo(s) apagado(s)")
    return {
        "ini_real": round(ini, 2), "fim_real": round(fim, 2), "duracao_s": round(dur, 2),
        "enquadramentos": tipos, "planos": len(segs), "correcoes_aplicadas": ntroc, "selos_apagados": apagados,
        "legenda_numeros": nums,
        "resultado_path": subir(job["id"], nome + ".mp4", mp4, "video/mp4"),
        "capa_path": subir(job["id"], nome + ".jpg", os.path.join(tmp, nome + ".jpg"), "image/jpeg"),
        "palavras_path": subir(job["id"], nome + "-palavras.json", fp, "application/json"),
    }


# ---------------------------------------------------------------- C4: corte animado (Papel recortado)
RESPIRO = .07  # espaço acima do cabelo, em fração da altura do cabelo ao queixo


def falta_em_cima(rosto, H):
    """Pixels de respiro acima do cabelo que a gravação não tem (cabelo quase no topo do quadro)."""
    topo, base = rosto[0] * H, min(H, rosto[1] * H)
    return int(math.ceil(max(0, RESPIRO * (base - topo) - topo)))


def recorte_pessoa(lay, W, H, alvo_w, alvo_h, cy=None, faixa=None, rosto=None, cx_rosto=None):
    """Retângulo da fonte com a proporção alvo, centrado na pessoa daquele plano (igual ao animar.py).
    Fonte em pé (ou mais estreita que o alvo): corta a altura em vez de achatar a imagem. Fica a parte de cima,
    onde está o rosto (desce só se o rosto ficaria cortado), e a legenda já gravada, mais abaixo, sai do quadro.
    Fonte deitada com legenda gravada na parte de baixo: fecha o quadro acima da legenda, se não perder mais de
    metade da largura (ou de um quarto do quadro). Devolve (cw, ch, x, y, com_legenda): com_legenda = a legenda gravada ainda aparece.
    rosto = (topo, base) do rosto, 0-1: na fonte em pé o rosto aparece inteiro, com o queixo. Se ele for mais alto
    que o quadro, o recorte fica mais alto que a proporção alvo e o video_pessoa completa os lados com desfoque."""
    ch = H
    cw = min(W, int(ch * alvo_w / alvo_h))
    y = 0
    topo_leg = faixa[0] * H if faixa else None
    if cw == W:
        ch = min(H, int(round(W * alvo_h / alvo_w)))
        if topo_leg is not None and (not rosto or topo_leg >= min(H, rosto[1] * H)):
            # o quadro alto passaria pela legenda gravada: aproxima um pouco e termina acima dela
            alto = int(topo_leg) - 2 + (falta_em_cima(rosto, H) if rosto else 0)
            if .6 * ch <= alto < ch:
                ch, cw = alto, int(alto * alvo_w / alvo_h)
        if rosto:
            b = min(H, rosto[1] * H)
            falta = falta_em_cima(rosto, H)
            a = max(0, rosto[0] * H - RESPIRO * (b - rosto[0] * H))  # cabelo inteiro e um respiro acima dele
            ch = max(1, ch - falta)  # o que falta em cima entra como fundo desfocado (video_pessoa)
            lim = topo_leg if topo_leg is not None and topo_leg >= b else H
            if b - a > ch:
                ch = int(min(lim, math.ceil(b - a)))
            y = int(max(0, min(math.ceil(b) - ch, lim - ch)))  # desce só o que falta para o queixo entrar
        elif cy is not None and cy * H > ch * .7:  # rosto baixo: desce o quadro, sem passar da legenda
            y = cy * H - ch * .42
            # sem a faixa medida, não desce além de 62% da altura (onde costuma começar a legenda gravada)
            y = min(y, (topo_leg if topo_leg is not None else .62 * H) - ch)
            y = int(max(0, min(y, H - ch)))
    elif topo_leg is not None and topo_leg > .45 * H:
        ch2 = int(topo_leg) - 4
        cw2 = int(ch2 * alvo_w / alvo_h)
        if cw2 >= min(.5 * W, .75 * cw):
            ch, cw = ch2, cw2
    if lay['tipo'] == 'um':
        cx = lay['cx'] * W
    elif lay['tipo'] == 'dois':
        # os dois rostos precisam caber: se não couberem, o quadro abre para os lados (video_pessoa completa em cima)
        a, b = lay['rostos']
        cw = min(W, max(cw, int((b['cx'] - a['cx']) * W + 1.6 * H * max(a['tam'], b['tam']))))
        cx = (lay['rostos'][0]['cx'] + lay['rostos'][1]['cx']) / 2 * W
    else:
        cx = (cx_rosto if cx_rosto is not None else .5) * W
    x = int(min(max(cx - cw / 2, 0), W - cw)) // 2 * 2
    y = y // 2 * 2
    com_legenda = topo_leg is not None and y + ch > topo_leg + 2 and y < faixa[1] * H
    return cw // 2 * 2, ch // 2 * 2, x, y, com_legenda


def modos_sem_legenda(leg_div, leg_qua, pediu_sem, faixa):
    """Modos do animado em que a nossa legenda não entra: onde a gravada ainda aparece no quadro. Quem pede "sem a
    nossa legenda" quer evitar duas; se a gravada existe mas ficou fora do quadro, a nossa entra (senão a faixa
    sairia vazia). Sem legenda gravada medida, o pedido vale como está."""
    return [m for m, v in (("dividida", leg_div), ("pessoa", leg_qua)) if v or (pediu_sem and not faixa)]


def rosto_cx(rost, a, b):
    """Centro do maior rosto no trecho (0-1), para o quadro mais fechado não sair de cima da pessoa."""
    xs = [max(cs, key=lambda c: c[3])[0] for t, cs in rost if a <= t < b and cs]
    return float(np.median(xs)) if xs else None


def rosto_cy(rost, a, b):
    """Altura mediana (0-1) do rosto mais frequente entre a e b (segundos da fonte), ou None."""
    gs = grupos_de_rosto([c for t, c in rost if a <= t < b])
    return gs[0]['cy'] if gs else None


def rosto_caixa(rost, a, b):
    """(topo, base) da cabeça mais frequente entre a e b, 0-1: do alto do cabelo ao queixo, com folga para o balanço.
    O detector marca só o rosto (da testa ao queixo); o cabelo sobe mais uns 18% da altura dele. O topo pode dar
    um pouco menos que 0 quando o cabelo encosta na borda da gravação."""
    am = [c for t, c in rost if a <= t < b]
    gs = grupos_de_rosto(am)
    if not gs:
        return None
    cs = [c for q in am for c in q if abs(c[0] - gs[0]['cx']) <= .2 and c[3] >= .6 * gs[0]['tam']]
    if not cs:
        return None
    topo = float(np.percentile([c[1] - .68 * c[3] for c in cs], 10))
    base = float(np.percentile([c[1] + .60 * c[3] for c in cs], 90))
    return max(-.1, topo), min(1., base)


def video_pessoa(video, W, H, ini, dur, segs, sel, pres, alvo_w, alvo_h, saida, tmp, rost=None, faixa=None):
    """Vídeo da pessoa no tamanho do modo. Devolve True se a legenda já gravada ainda aparece em algum plano."""
    pre, ent = [], '[0:v]'
    for k, ((x0, y0, x1, y1), iv) in enumerate(zip(sel, pres)):
        if not iv:
            continue
        bx, by = max(int(max(x0 - .01, 0) * W) // 2 * 2, 2), max(int(max(y0 - .01, 0) * H) // 2 * 2, 2)
        bw = min(int(min(x1 + .01, 1) * W) // 2 * 2 - bx, W - bx - 2)
        bh = min(int(min(y1 + .01, 1) * H) // 2 * 2 - by, H - by - 2)
        quando = '+'.join(f'between(t,{a:.2f},{b:.2f})' for a, b in iv)
        pre.append(f"{ent}delogo=x={bx}:y={by}:w={bw}:h={bh}:enable='{quando}'[sl{k}]")
        ent = f'[sl{k}]'
    n = len(segs)
    pre.append(f'{ent}split={n}' + ''.join(f'[e{k}]' for k in range(n)) if n > 1 else f'{ent}null[e0]')
    partes, leg_aparece = [], False
    for k, (a, b, lay) in enumerate(segs):
        cy = rosto_cy(rost or [], ini + a, ini + b)
        caixa = rosto_caixa(rost or [], ini + a, ini + b)
        cw, ch, x, y, com_leg = recorte_pessoa(lay, W, H, alvo_w, alvo_h, cy, faixa, caixa,
                                                rosto_cx(rost or [], ini + a, ini + b))
        em_pe = H * alvo_w / alvo_h >= W
        falta = falta_em_cima(caixa, H) if caixa and em_pe and y == 0 else 0
        leg_aparece = leg_aparece or com_leg
        corte = f'[e{k}]trim={a:.3f}:{b:.3f},setpts=PTS-STARTPTS,crop={cw}:{ch}:{x}:{y}'
        larga = cw / ch > alvo_w / alvo_h * 1.02  # duas pessoas longe uma da outra
        if falta or larga or cw / ch < alvo_w / alvo_h * .98:
            # cabeça mais alta que o quadro ou sem respiro em cima: a pessoa inteira, encostada embaixo, sobre o
            # próprio fundo desfocado, com a borda de cima e as dos lados esfumadas para não aparecer a emenda
            ph = int(alvo_w * ch / cw if larga else alvo_h * ch / (ch + falta)) // 2 * 2
            pw = min(alvo_w, int(round(cw * ph / ch))) // 2 * 2
            fy, fx = (max(8, min(40, alvo_h - ph)) if falta or larga else 0), (min(40, (alvo_w - pw) // 2) if pw < alvo_w - 2 else 0)
            alfa = '*'.join(([f'min(1,Y/{fy})'] if fy else []) + ([f'min(1,min(X,W-1-X)/{fx})'] if fx else [])) or '1'
            n_q = int((b - a) * 30) + 30
            partes.append(f'{corte},split[p{k}a][p{k}b];[p{k}a]scale={alvo_w}:{alvo_h}:force_original_aspect_ratio=increase,'
                          f'crop={alvo_w}:{alvo_h},boxblur=24:2,eq=brightness=-0.08[p{k}f];'
                          f'[p{k}b]scale={pw}:{ph},format=yuva420p[p{k}g];'
                          f"color=black:s={pw}x{ph}:r=30:d=0.04,format=gray,geq=lum='255*{alfa}',"
                          f'loop=loop={n_q}:size=1,setpts=N/30/TB[p{k}m];'
                          f'[p{k}g][p{k}m]alphamerge[p{k}h];'
                          f'[p{k}f][p{k}h]overlay=(W-w)/2:H-h,format=yuv420p,setsar=1[v{k}]')
        else:
            partes.append(f'{corte},scale={alvo_w}:{alvo_h},setsar=1[v{k}]')
    fc = ';'.join(pre + partes) + ';' + ''.join(f'[v{k}]' for k in range(n)) + f'concat=n={n}:v=1:a=0,fps=30[vo]'
    ff = os.path.join(tmp, os.path.basename(saida) + '.filtro.txt')
    open(ff, 'w', encoding='utf-8').write(fc)
    resto = ['-map', '[vo]', '-an', '-c:v', 'libx264', '-preset', 'veryfast', '-crf', '20',
             '-pix_fmt', 'yuv420p', '-g', '30', '-movflags', '+faststart', saida]
    try:
        sh('ffmpeg', '-v', 'error', '-y', '-ss', f'{ini:.3f}', '-t', f'{dur:.3f}', '-i', video, '-/filter_complex', ff, *resto)
    except RuntimeError as er:  # ffmpeg antigo (antes da 7): mesma coisa com -filter_complex_script
        if 'filter_complex' not in str(er):
            raise
        sh('ffmpeg', '-v', 'error', '-y', '-ss', f'{ini:.3f}', '-t', f'{dur:.3f}', '-i', video, '-filter_complex_script', ff, *resto)
    return leg_aparece


def conferir_roteiro(rot, dur):
    """Confere o roteiro antes de gastar tempo de render: modos, cenas, ícones e tempos dentro do corte."""
    import importlib.util
    spec = importlib.util.spec_from_file_location("kit", ANIMAR / "kit.py")
    kit = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(kit)
    erros = []
    modos = rot.get("modos") or []
    for m in modos:
        if m.get("modo") not in ("animacao", "dividida", "pessoa"):
            erros.append(f"modo desconhecido: {m.get('modo')}")
    if not rot.get("cenas"):
        erros.append("roteiro sem cenas")
    for i, c in enumerate(rot.get("cenas") or []):
        if not (0 <= float(c.get("ini", -1)) < float(c.get("fim", -1)) <= dur + .5):
            erros.append(f"cena {i + 1}: tempo fora do corte")
        for el in c.get("elementos") or []:
            if el.get("tipo") == "icone" and el.get("nome") not in kit.ICONES:
                erros.append(f"cena {i + 1}: ícone desconhecido '{el.get('nome')}'")
            if el.get("tipo") == "boneco":
                est = el.get("estilo") or {}
                if est.get("humor", "feliz") not in ("feliz", "triste", "surpreso", "bravo"):
                    erros.append(f"cena {i + 1}: humor desconhecido '{est.get('humor')}'")
                if est.get("acessorio") not in (None, "gravata", "oculos", "chapeu", "bengala", "maleta"):
                    erros.append(f"cena {i + 1}: acessório desconhecido '{est.get('acessorio')}'")
            if el.get("tipo") not in ("icone", "boneco", "barra"):
                erros.append(f"cena {i + 1}: elemento desconhecido '{el.get('tipo')}'")
    return erros


def renderizar(proj, saida):
    """Render sem tela (Chrome headless) do projeto HyperFrames; devolve os segundos gastos."""
    t0 = time.time()
    r = subprocess.run(["npx", "--yes", HYPERFRAMES, "render", "--output", saida], cwd=proj,
                       capture_output=True, text=True, errors="replace")
    if r.returncode or not os.path.exists(saida):
        raise RuntimeError(f"render do HyperFrames falhou: {(r.stderr or r.stdout)[-900:]}")
    return time.time() - t0


def job_montar_animado(job, tmp):
    import shutil
    sys.path.insert(0, str(ANIMAR))
    import layout
    e = job["entrada"]
    n = int(e["ordem"])
    nome = f"corte-{n:02d}-animado"
    rot = e.get("roteiro")
    if isinstance(rot, str):
        rot = json.loads(rot)
    if not isinstance(rot, dict):
        raise Recusado("o corte não tem roteiro de cenas aprovado")
    ini, fim = float(e["ini_real"]), float(e["fim_real"])
    dur = round(fim - ini, 2)
    erros = conferir_roteiro(rot, dur)
    if erros:
        raise Recusado("roteiro com problema: " + "; ".join(erros[:6]))
    video = os.path.join(tmp, "original")
    fprep, fpal, fsel = (os.path.join(tmp, x) for x in ("preparar.json", "palavras-corte.json", "selos.png"))
    baixar(e["video_url"], video)
    baixar(e["preparar_url"], fprep)
    baixar(e["palavras_corte_url"], fpal)
    prep = json.load(open(fprep))
    W, H, _ = sonda(video)
    sel = prep.get("selos") or []
    if sel:
        baixar(e["selos_url"], fsel)
    pres = selos_presentes(video, ini, dur, fsel, sel) if sel else []
    segs = [[a - ini, b - ini, l] for a, b, l in segmentos(ini, fim, prep.get("cenas") or [], prep.get("rostos") or [], W, H)]

    proj = os.path.join(tmp, nome)
    ast = os.path.join(proj, "assets")
    shutil.copytree(ANIMAR / "modelo" / "assets", ast)
    shutil.copy(FONTES / "ArchivoBlack-Regular.ttf", ast)
    for f in ("hyperframes.json", "package.json", "meta.json"):
        txt = (ANIMAR / "modelo" / f).read_text(encoding="utf-8").replace("corte-disney", nome)
        open(os.path.join(proj, f), "w", encoding="utf-8").write(txt)
    t0 = time.time()
    # tela dividida: a pessoa ocupa 60% (layout.PESSOA_ALT) e começa onde a faixa da legenda termina
    # medida de novo neste trecho: a do preparo pode ser antiga ou de outro plano
    faixa = (legenda_queimada(video, W, H, dur, ini) or {}).get("faixa")
    rost = prep.get("rostos") or []
    leg_div = video_pessoa(video, W, H, ini, dur, segs, sel, pres, 1080, layout.PESSOA_ALT, os.path.join(ast, "pessoa-dividida.mp4"), tmp, rost, faixa)
    leg_qua = video_pessoa(video, W, H, ini, dur, segs, sel, pres, 1000, 588, os.path.join(ast, "pessoa-quadro.mp4"), tmp, rost, faixa)
    sem_leg = modos_sem_legenda(leg_div, leg_qua, e.get("sem_legenda"), faixa)
    sh("ffmpeg", "-v", "error", "-y", "-ss", f"{ini:.3f}", "-t", f"{dur:.3f}", "-i", video,
       "-vn", "-c:a", "aac", "-b:a", "192k", "-af", "afade=t=in:d=0.04", os.path.join(ast, "voz.m4a"))
    os.remove(video)
    log(f"  {nome}: pessoa e voz em {time.time() - t0:.0f}s")
    rot = {k: rot[k] for k in ("modos", "correcoes", "destaques", "cenas") if k in rot}
    rot, ajustes = layout.arrumar(rot)
    if ajustes:
        log(f"  {nome}: {len(ajustes)} ajuste(s) de sobreposição")
    rot.update({"sem_legenda_modos": sem_leg,"audio": "assets/voz.m4a", "duracao": dur, "palavras_arquivo": fpal,
                "videos": {"dividida": "assets/pessoa-dividida.mp4", "quadro": "assets/pessoa-quadro.mp4"}})
    rf = os.path.join(tmp, "roteiro-completo.json")
    json.dump(rot, open(rf, "w", encoding="utf-8"), ensure_ascii=False)
    sh(sys.executable, str(ANIMAR / "montar.py"), rf, proj)
    saida = os.path.join(tmp, nome + ".mp4")
    seg_render = renderizar(proj, saida)
    log(f"  {nome}: render em {seg_render:.0f}s ({len(rot['cenas'])} cenas, {dur:.0f} s de vídeo)")
    w2, h2, d2 = sonda(saida)
    if (w2, h2) != (LW, LH) or abs(d2 - dur) > .8:
        raise RuntimeError(f"animado saiu {w2}x{h2} com {d2:.1f}s; esperado {LW}x{LH} com {dur:.1f}s")
    capa = os.path.join(tmp, nome + ".jpg")
    sh("ffmpeg", "-v", "error", "-y", "-ss", str(min(3.0, dur / 2)), "-i", saida, "-frames:v", "1", "-vf", "scale=360:-2", capa)
    return {
        "duracao_s": round(d2, 2), "cenas": len(rot["cenas"]), "render_s": round(seg_render),
        "ajustes_layout": ajustes, "sem_legenda_modos": sem_leg,
        "animado_path": subir(job["id"], nome + ".mp4", saida, "video/mp4"),
        "capa_animado_path": subir(job["id"], nome + ".jpg", capa, "image/jpeg"),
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
    log("tipos:", ",".join(TIPOS))
    while time.time() - inicio < MAX_MIN * 60:
        try:
            r = api("pegar", {"tipos": TIPOS})
        except RuntimeError as er:  # site publicado ainda sem a C4: pede só os tipos que ele conhece
            if " 400" not in str(er):
                raise
            log("site sem a C4: pegando só os 3 tipos antigos")
            r = api("pegar", {"tipos": TIPOS[:3]})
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
                fazer = {"cortes_preparar": job_preparar, "transcricao_palavras": job_transcricao, "cortes_cortar": job_cortar,
                         "cortes_montar_animado": job_montar_animado}[job["tipo"]]
                res = fazer(job, tmp)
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
