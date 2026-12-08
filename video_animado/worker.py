# Worker de CPU do "Vídeo animado" (DarkFactory).
# Pega jobs transcricao_palavras e montagem_video_animado em /api/public/fabrica/video-animado/worker/*,
# processa e conclui. Contrato: src/fabrica/video-animado/README.md no app.
#
# Uso: python video_animado/worker.py            (fila real; precisa FABRICA_URL e FABRICA_WORKER_TOKEN)
#      cenas[].falas opcional: trechos [[ini, fim]] em que o personagem do desenho fala; fora deles a boca fecha.
#      desenhos[].boca_caixa opcional: [ymin, xmin, ymax, xmax] 0-1000 (do Gemini) onde fica a boca; a troca procura só ali.
#      VA_SIMULADO=<pasta> python ...             (teste local: lê jobs de <pasta>/jobs/*.json, grava saídas em <pasta>/saida)
import json, math, os, re, subprocess, sys, tempfile, time, traceback, urllib.request, wave
from pathlib import Path

import numpy as np
from PIL import Image

BASE = os.environ.get("FABRICA_URL", "").rstrip("/")
TOKEN = os.environ.get("FABRICA_WORKER_TOKEN", "")
MAX_MIN = float(os.environ.get("MAX_MINUTOS", "40"))
SIM = os.environ.get("VA_SIMULADO")
RAIZ = Path(__file__).resolve().parent.parent
FONTES = RAIZ / "fonts"
W, H, FPS = 1080, 1920, 30


def log(*a):
    print(time.strftime("%H:%M:%S"), *a, flush=True)


# ---------------------------------------------------------------- API
def api(acao, corpo):
    if SIM:
        return api_simulada(acao, corpo)
    if not BASE or not TOKEN:
        raise RuntimeError("FABRICA_URL e FABRICA_WORKER_TOKEN precisam estar configurados")
    dados = json.dumps(corpo).encode()
    for tentativa in range(4):
        try:
            req = urllib.request.Request(f"{BASE}/api/public/fabrica/video-animado/worker/{acao}", data=dados, method="POST",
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
            feito = pasta / "saida" / (job["id"] + ".concluido.json")
            if not feito.exists():
                return {"job": job}
        return {"job": None}
    if acao == "upload-url":
        return {"upload_url": "file://" + str(pasta / "saida" / (corpo["job_id"] + ".mp4")),
                "resultado_path": f"video-animado/{corpo['job_id']}/resultado.mp4"}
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
            with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "DarkFactory-worker"}), timeout=120) as r, open(destino, "wb") as f:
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


def enviar(upload_url, arquivo):
    if upload_url.startswith("file://"):
        import shutil
        shutil.copy(arquivo, upload_url[7:])
        return
    dados = open(arquivo, "rb").read()
    for tentativa in range(3):
        try:
            req = urllib.request.Request(upload_url, data=dados, method="PUT", headers={"content-type": "video/mp4", "x-upsert": "true"})
            with urllib.request.urlopen(req, timeout=600) as r:
                if r.status < 300:
                    return
        except Exception as e:
            if tentativa == 2:
                raise RuntimeError(f"upload falhou: {e}")
        time.sleep(5)


def sh(*cmd):
    r = subprocess.run(cmd, capture_output=True, text=True, errors="replace")
    if r.returncode:
        raise RuntimeError(f"{cmd[0]} falhou: {r.stderr[-800:]}")
    return r.stdout


def duracao(arq):
    return float(sh("ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", arq).strip())


# ---------------------------------------------------------------- transcrição (parakeet local, CPU)
_modelo = None


def transcrever(wav16):
    global _modelo
    import onnx_asr
    if _modelo is None:
        _modelo = onnx_asr.load_model("nemo-parakeet-tdt-0.6b-v3", quantization="int8").with_timestamps()
    w = wave.open(wav16)
    sr = w.getframerate()
    a = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16).astype(np.float32) / 32768
    cortes = [0]
    i = 0
    while len(a) - i > 30 * sr:  # pedaços de 20–30 s cortados no ponto mais silencioso
        lo, hi = i + 20 * sr, i + 30 * sr
        f = int(0.1 * sr)
        e = [np.abs(a[j:j + f]).mean() for j in range(lo, hi, f)]
        c = lo + int(np.argmin(e)) * f + f // 2
        cortes.append(c)
        i = c
    cortes.append(len(a))
    out = []
    for s, e in zip(cortes, cortes[1:]):
        r = _modelo.recognize(a[s:e])
        off = s / sr
        cur, st = "", 0.0
        for t, ts in zip(r.tokens, r.timestamps):
            if t.startswith(" ") and cur:
                out.append({"p": cur, "t": round(st, 2)})
                cur = ""
            if not cur:
                st = ts + off
            cur += t.strip()
        if cur:
            out.append({"p": cur, "t": round(st, 2)})
    return out


def job_transcricao(job, tmp):
    e = job["entrada"]
    video = os.path.join(tmp, "original.mp4")
    baixar(e["video_url"], video)
    wav = os.path.join(tmp, "a16.wav")
    sh("ffmpeg", "-y", "-loglevel", "error", "-i", video, "-vn", "-ac", "1", "-ar", "16000", wav)
    palavras = transcrever(wav)
    if not palavras:
        raise RuntimeError("nenhuma fala reconhecida no vídeo")
    return {"transcricao": palavras, "duracao_s": round(duracao(video), 2)}


# ---------------------------------------------------------------- legenda ASS
def ts(s):
    return f"{int(s // 3600)}:{int(s % 3600 // 60):02d}:{s % 60:05.2f}"


def legenda_ass(palavras, cenas, fim, estilo, marca, arq):
    palito = estilo.get("fonte") == "manuscrita" or estilo.get("caixa") == "minusculas"
    def destaque_da(t):
        for c in cenas:
            if c["ini"] <= t < c["fim"]:
                return (c.get("palavra_destaque") or "").lower().split()
        return []
    bl, cur = [], []
    for x in palavras:
        p, t = x["p"], x["t"]
        if t >= fim - 0.05:
            break
        if cur and (t - cur[-1][1] > 0.6 or len(cur) >= 4):
            bl.append(cur)
            cur = []
        cur.append((p, t))
        if p[-1] in ".?!,":
            bl.append(cur)
            cur = []
    if cur:
        bl.append(cur)
    m = []
    for b in bl:  # junta palavra curta solta no bloco anterior
        if m and len(b) == 1 and len(b[0][0]) <= 3:
            m[-1] += b
        else:
            m.append(b)
    Y, Wt = r"{\c&H00E5FF&}", r"{\c&HFFFFFF&}"
    linhas = []
    for j, b in enumerate(m):
        a = b[0][1]
        e = m[j + 1][0][1] if j + 1 < len(m) else fim
        e = min(e, b[-1][1] + 1.2)
        k = destaque_da(a)
        out = []
        for p, _ in b:
            base = re.sub(r"[^\wÀ-ú]", "", p).lower()
            hit = base and any(base == re.sub(r"[^\wÀ-ú]", "", q) or (len(base) > 4 and base in q) or (len(q) > 4 and q in base) for q in k)
            txt = p.lower() if palito else p.upper()
            out.append(Y + txt + Wt if hit and not palito else txt)
        linhas.append(f"Dialogue: 0,{ts(a)},{ts(e)},Leg,,0,0,0,,{' '.join(out)}")
    if palito:
        leg = "Style: Leg,Comic Neue,70,&H00FFFFFF,&H00FFFFFF,&H00000000,&H00000000,-1,0,0,0,100,100,0,0,1,5,0,8,90,90,220,1"
    else:
        leg = "Style: Leg,Inter,80,&H00FFFFFF,&H00FFFFFF,&H00000000,&H64000000,-1,0,0,0,100,100,0,0,1,7,3,8,90,90,230,1"
    marca_estilo = ""
    texto = (marca or {}).get("texto") or ""
    if texto.strip():
        alin = {"sup_esq": 7, "sup_dir": 9, "inf_esq": 1, "inf_dir": 3}.get(marca.get("posicao"), 3)
        tam = {"pequeno": 40, "medio": 54, "grande": 72}.get(marca.get("tamanho"), 54)
        op = max(20, min(100, int(marca.get("opacidade") or 70)))
        alfa = f"{round(255 * (1 - op / 100)):02X}"
        mv = 140 if alin in (1, 3) else 90  # longe da legenda (topo) e da borda de baixo
        marca_estilo = f"Style: Marca,Inter,{tam},&H{alfa}FFFFFF,&H{alfa}FFFFFF,&H{alfa}000000,&H00000000,-1,0,0,0,100,100,0,0,1,3,1,{alin},60,60,{mv},1"
        texto_ass = texto.replace("{", "(").replace("}", ")").replace("\\", "/")
        linhas.append(f"Dialogue: 1,{ts(0)},{ts(fim)},Marca,,0,0,0,,{texto_ass}")
    cab = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {W}
PlayResY: {H}
WrapStyle: 0

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
{leg}
{marca_estilo}

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    Path(arq).write_text(cab + "\n".join(linhas) + "\n", encoding="utf-8")


# ---------------------------------------------------------------- montagem (boca pelo volume, tremida, salto, zoom lento)
# ---------------------------------------------------------------- boca: alinhar o par e trocar só a boca
# A versão "fechada" vem de uma edição que redesenha a cena inteira, às vezes deslocada alguns pixels.
# Alternar as duas imagens inteiras faz o cenário pular a cada sílaba. Aqui a fechada é alinhada sobre a
# aberta e só a região da boca é copiada, com borda suave. O resto do quadro fica sempre igual.
def _cinza(arr):
    return arr.astype(np.float32) @ np.array([0.299, 0.587, 0.114], np.float32)


def _desloc(a, b):
    """Translação inteira (dy, dx) que põe b em cima de a (correlação de fase)."""
    A = np.fft.fft2(a - a.mean())
    B = np.fft.fft2(b - b.mean())
    R = A * np.conj(B)
    R /= np.abs(R) + 1e-6
    c = np.fft.ifft2(R).real
    dy, dx = np.unravel_index(int(np.argmax(c)), c.shape)
    h, w = a.shape
    dy = dy - h if dy > h // 2 else dy
    dx = dx - w if dx > w // 2 else dx
    return int(dy), int(dx)


def _maior_mancha(mask, bloco=6, prefere=None):
    """Maior mancha compacta de blocos densos: (x0, y0, x1, y1, pixels) ou None.
    Com `prefere`, uma mancha que contém esses pixels ganha de qualquer outra que não contém."""
    h, w = mask.shape
    gh, gw = h // bloco, w // bloco
    dens = mask[:gh * bloco, :gw * bloco].reshape(gh, bloco, gw, bloco).mean(axis=(1, 3))
    liga = dens > 0.3
    visto = np.zeros_like(liga)
    melhor = None
    for y0 in range(gh):
        for x0 in range(gw):
            if not liga[y0, x0] or visto[y0, x0]:
                continue
            pilha, cel = [(y0, x0)], []
            visto[y0, x0] = True
            while pilha:
                y, x = pilha.pop()
                cel.append((y, x))
                for yy in (y - 1, y, y + 1):
                    for xx in (x - 1, x, x + 1):
                        if 0 <= yy < gh and 0 <= xx < gw and liga[yy, xx] and not visto[yy, xx]:
                            visto[yy, xx] = True
                            pilha.append((yy, xx))
            ys = [c[0] for c in cel]
            xs = [c[1] for c in cel]
            px = float(sum(dens[c] for c in cel)) * bloco * bloco
            bw, bh = (max(xs) - min(xs) + 1) * bloco, (max(ys) - min(ys) + 1) * bloco
            if bw > w * 0.4 or bh > h * 0.25 or px / (bw * bh) < 0.25:
                continue  # contorno redesenhado ou cenário: não é boca
            caixa = (min(xs) * bloco, min(ys) * bloco, (max(xs) + 1) * bloco, (max(ys) + 1) * bloco)
            tem = 0
            if prefere is not None:
                tem = int(prefere[caixa[1]:caixa[3], caixa[0]:caixa[2]].sum() >= 15)
            if not melhor or (tem, px) > (melhor[5], melhor[4]):
                melhor = caixa + (px, tem)
    return melhor[:5] if melhor else None


def _caixa_pela_diferenca(ga, gf, regiao):
    """Boca 3D (sorriso com dente, lábio sem miolo escuro) não vira mancha escura nem branca. Se a diferença
    entre aberta e fechada está concentrada na caixa do Gemini (bem mais densa ali que no resto do quadro),
    a boca mexe: devolve a caixa dos pixels que mudaram. A trava de borda (erro_borda) continua valendo
    depois, e recusa fechada redesenhada em volta da boca."""
    ry0, rx0, ry1, rx1 = regiao
    dif = np.abs(ga - gf) > 40
    dentro = dif[ry0:ry1, rx0:rx1]
    n_dentro = int(dentro.sum())
    fora = (int(dif.sum()) - n_dentro) / max(1, dif.size - dentro.size)
    if n_dentro < 80 or dentro.mean() < 0.03 or dentro.mean() < 3 * fora:
        return None
    ys, xs = np.nonzero(dentro)
    x0, y0 = rx0 + int(np.percentile(xs, 2)), ry0 + int(np.percentile(ys, 2))
    x1, y1 = rx0 + int(np.percentile(xs, 98)) + 1, ry0 + int(np.percentile(ys, 98)) + 1
    return (x0, y0, x1, y1, float(n_dentro))


def _vermelho(arr):
    r, g, b = (arr[..., i].astype(np.int16) for i in range(3))
    return (r > 170) & (r - g > 90) & (r - b > 60) & (g < 140)


def preparar_boca(aberta_path, fechada_path, saida_path, medidas=None, caixa=None):
    """Grava em saida_path a aberta com só a boca da fechada. Devolve (caminho|None, motivo).

    Recusa (e o desenho fica parado, com aviso) quando não acha a boca ou quando a fechada foi
    redesenhada em volta da boca: copiar daria fantasma (óculos duplos, mão borrada, rosto sem boca)."""
    from PIL import ImageDraw, ImageFilter
    a_im = Image.open(aberta_path).convert("RGB")
    f_im = Image.open(fechada_path).convert("RGB").resize(a_im.size, Image.LANCZOS)
    a, f = np.asarray(a_im), np.asarray(f_im)
    ga, gf = _cinza(a), _cinza(f)
    H, W = ga.shape
    area = H * W
    dy, dx = _desloc(ga, gf)
    if abs(dy) > 80 or abs(dx) > 80:
        dy = dx = 0
    f = np.roll(f, (dy, dx), axis=(0, 1))
    gf = np.roll(gf, (dy, dx), axis=(0, 1))
    # boca aberta = miolo escuro ou língua na aberta que vira pele clara na fechada;
    # se houver língua, a mancha com língua ganha (sobrancelha e mão não têm língua)
    lingua = _vermelho(a) & ~_vermelho(f)
    escura = ((ga < 120) | lingua) & (gf - ga > 50)
    # sorriso aberto mostra dente branco onde a fechada tem pele ou barba (mais escuras)
    dentes = (a.min(axis=2) > 190) & (a.max(axis=2).astype(np.int16) - a.min(axis=2) < 40) & (ga - gf > 50)
    # 1ª tentativa (a de sempre): miolo escuro ou língua no quadro inteiro
    mancha = _maior_mancha(escura, prefere=lingua)
    if mancha and mancha[4] < area * 0.0004:
        mancha = None
    if caixa:
        # O Gemini disse onde fica a boca (aberta e fechada, unidas). Se a 1ª tentativa achou outra coisa
        # (olho, sobrancelha) ou nada, procura só ali, com folga, aceitando dente branco e boca pequena ("o").
        cy0, cx0, cy1, cx1 = (int(v * n / 1000) for v, n in zip(caixa, (H, W, H, W)))
        fy, fx = max(12, (cy1 - cy0) * 3 // 10), max(12, (cx1 - cx0) * 3 // 10)
        ry0, rx0, ry1, rx1 = max(0, cy0 - fy), max(0, cx0 - fx), min(H, cy1 + fy), min(W, cx1 + fx)
        if mancha and not (rx0 <= (mancha[0] + mancha[2]) / 2 <= rx1 and ry0 <= (mancha[1] + mancha[3]) / 2 <= ry1):
            mancha = None
        if not mancha:
            dentro = np.zeros_like(escura)
            dentro[ry0:ry1, rx0:rx1] = True
            mancha = _maior_mancha((escura | dentes) & dentro, prefere=lingua | dentes)
            if not mancha or mancha[4] < area * 0.00006:
                mancha = _caixa_pela_diferenca(ga, gf, (ry0, rx0, ry1, rx1))
            if not mancha:
                return None, "boca não mexe: a imagem aberta saiu com a boca fechada"
            mx0, my0 = min(mancha[0], max(0, cx0)), min(mancha[1], max(0, cy0))
            mx1, my1 = max(mancha[2], min(W, cx1)), max(mancha[3], min(H, cy1))
            # a boca fechada pode ser mais larga que a caixa (um "o" vira um sorriso): a troca cobre o traço
            # inteiro. Só para os lados e um pouco para cima/baixo: subir demais pega olho e óculos.
            fech = (gf < 120) & (ga - gf > 50)
            vx = max(16, mx1 - mx0)
            jy0, jy1, jx0, jx1 = max(0, my0 - 12), min(H, my1 + 12), max(0, mx0 - vx), min(W, mx1 + vx)
            ys, xs = np.nonzero(fech[jy0:jy1, jx0:jx1])
            if len(ys) >= 15:  # traço fino: caixa dos pixels, sem exigir mancha cheia
                mx0, my0 = min(mx0, jx0 + int(np.percentile(xs, 2))), min(my0, jy0 + int(np.percentile(ys, 2)))
                mx1, my1 = max(mx1, jx0 + int(np.percentile(xs, 98)) + 1), max(my1, jy0 + int(np.percentile(ys, 98)) + 1)
            mancha = (mx0, my0, mx1, my1)
    # sem a caixa do Gemini só vale a 1ª tentativa: dente branco no quadro inteiro confunde com rosto de
    # pele branca, e boca pequena confunde com olho
    if not mancha:
        return None, "boca não mexe: a imagem aberta saiu com a boca fechada"
    x0, y0, x1, y1 = mancha[:4]
    mw, mh = x1 - x0, y1 - y0
    m = int(max(16, 0.3 * max(mw, mh)))
    X0, Y0 = max(0, x0 - m), max(0, y0 - m)
    X1, Y1 = min(W, x1 + m), min(H, y1 + m)
    # ajuste fino do alinhamento só em volta da boca
    p = 24
    ry0, ry1, rx0, rx1 = max(0, Y0 - p), min(H, Y1 + p), max(0, X0 - p), min(W, X1 + p)
    ly, lx = _desloc(ga[ry0:ry1, rx0:rx1], gf[ry0:ry1, rx0:rx1])
    if abs(ly) <= 12 and abs(lx) <= 12:
        f = np.roll(f, (ly, lx), axis=(0, 1))
        gf = np.roll(gf, (ly, lx), axis=(0, 1))
    masc = Image.new("L", a_im.size, 0)
    # a parte cheia da máscara cobre a boca aberta inteira (senão sobra o contorno dela em volta da fechada)
    ImageDraw.Draw(masc).ellipse((X0, Y0, X1, Y1), fill=255)
    masc = masc.filter(ImageFilter.GaussianBlur(max(3, m // 4)))
    mk = np.asarray(masc, np.float32) / 255
    # olhos e sobrancelhas ficam logo acima da boca: a troca não sobe mais que alguns pixels acima dela
    topo = np.clip((np.arange(H, dtype=np.float32) - (y0 - 16)) / 12, 0, 1)
    mk = mk * topo[:, None]
    masc = Image.fromarray((mk * 255).astype(np.uint8))
    # conferências: a fechada tem traço de boca no lugar, e a borda da troca bate com a aberta
    linha = float((gf[y0:y1, x0:x1] < 110).mean(axis=1).max())  # um traço horizontal enche uma linha
    borda = (mk > 0.05) & (mk < 0.95)
    erro_borda = float(np.abs(ga - gf)[borda].mean()) if borda.any() else 0.0
    if medidas is not None:
        medidas.update(linha=linha, erro_borda=erro_borda, caixa=(x0, y0, x1, y1))
    if erro_borda > BOCA_ERRO_BORDA:
        return None, f"boca não mexe: a fechada foi redesenhada em volta da boca (erro {erro_borda:.0f})"
    if linha < 0.15:
        # A fechada saiu sem boca (pele lisa) mas igual em volta: o robô desenha a boca fechada ali,
        # um traço na cor do contorno do próprio desenho, no lugar e na largura da boca aberta.
        f = _desenhar_boca_fechada(f, a, ga, (x0, y0, x1, y1))
        if medidas is not None:
            medidas.update(boca_desenhada=True)
        Image.composite(Image.fromarray(f), a_im, masc).save(saida_path)
        return saida_path, f"ok, boca fechada desenhada pelo robô (a fechada saiu sem boca; boca {mw}x{mh}px; borda {erro_borda:.0f})"
    Image.composite(Image.fromarray(f), a_im, masc).save(saida_path)
    return saida_path, f"ok (desloc {dy},{dx}; boca {mw}x{mh}px; borda {erro_borda:.0f})"


def _desenhar_boca_fechada(f, a, ga, caixa):
    """Traço levemente curvo de boca fechada sobre a fechada sem boca, na cor do contorno do desenho."""
    from PIL import ImageDraw
    x0, y0, x1, y1 = caixa
    H, W = ga.shape
    mw, mh = x1 - x0, y1 - y0
    # cor do contorno: os pixels mais escuros do rosto em volta da boca (nariz, queixo, linhas)
    vy0, vy1 = max(0, y0 - 2 * mh), min(H, y1 + 2 * mh)
    vx0, vx1 = max(0, x0 - mw), min(W, x1 + mw)
    viz = ga[vy0:vy1, vx0:vx1]
    escuros = viz <= np.percentile(viz, 3)
    cor = tuple(int(c) for c in a[vy0:vy1, vx0:vx1][escuros].mean(axis=0)) if escuros.any() else (40, 30, 30)
    esp = max(4, round(W / 200))
    cx, cy = (x0 + x1) / 2, y0 + mh * 0.45
    meia = mw * 0.4
    curva = max(2.0, mh * 0.08)
    pts = [(cx + meia * t, cy + curva * (t * t - 1) * -1 * 0.5) for t in np.linspace(-1, 1, 24)]
    im = Image.fromarray(np.ascontiguousarray(f))
    ImageDraw.Draw(im).line(pts, fill=cor, width=esp, joint="curve")
    return np.asarray(im)


BOCA_ERRO_BORDA = 20


def faixas_pretas(caminho, minimo=16, teto=0.3):
    """Linhas pretas lisas no topo e na base (letterbox que o gerador às vezes põe no 9:16): (topo, base) em px.
    Faixa menor que `minimo` ou maior que `teto` da altura é ignorada (cena escura de verdade não é cortada)."""
    a = np.asarray(Image.open(caminho).convert("L"), np.float32)
    h = a.shape[0]
    m, s = a.mean(axis=1), a.std(axis=1)
    def conta(linhas):
        n = 0
        for i in linhas:
            if m[i] >= 14 or s[i] >= 12:
                break
            n += 1
        return n
    topo, base = conta(range(h)), conta(range(h - 1, -1, -1))
    topo = topo if minimo <= topo <= h * teto else 0
    base = base if minimo <= base <= h * teto else 0
    return topo, base


def boca_por_quadro(rms, fala, adianta=2):
    """Aberta/fechada por quadro: adiantada 2 quadros, fecha nas quedas entre sílabas, mínimo 2 quadros por estado."""
    n = len(rms)
    s = np.concatenate([rms[adianta:], np.zeros(adianta)])
    pico = np.array([s[max(0, i - 3):i + 4].max() for i in range(n)])
    abre = (s > fala) & (s >= 0.55 * pico)
    i = 0
    while i < n:
        j = i
        while j < n and abre[j] == abre[i]:
            j += 1
        if j - i < 2 and i > 0:
            abre[i:j] = abre[i - 1]
        i = j
    return abre


def job_montagem(job, tmp):
    e = job["entrada"]
    video = os.path.join(tmp, "original.mp4")
    baixar(e["video_url"], video)
    dur_video = duracao(video)
    cenas = sorted(e["cenas"], key=lambda c: c["ini"])
    if not cenas:
        raise RuntimeError("storyboard sem cenas")
    TOT = min(max(c["fim"] for c in cenas), dur_video)
    imgs = {}
    avisos = []
    corte = {}  # caminho -> (topo, base) das faixas pretas, medidas na aberta e iguais para a fechada
    for d in e["desenhos"]:
        a = os.path.join(tmp, f"d_{d['id']}_a.png")
        baixar(d["aberta_url"], a)
        fx = faixas_pretas(a)
        if any(fx):
            log(f"desenho {d['id']}: faixa preta {fx[0]}px no topo e {fx[1]}px na base, cortada e ampliada para 9:16")
        f = None
        if d.get("fechada_url"):
            bruta = os.path.join(tmp, f"d_{d['id']}_f_bruta.png")
            baixar(d["fechada_url"], bruta)
            f, motivo = preparar_boca(a, bruta, os.path.join(tmp, f"d_{d['id']}_f.png"), caixa=d.get("boca_caixa"))
            log(f"desenho {d['id']}: {motivo}")
            if not f:
                avisos.append({"desenho_id": d["id"], "aviso": "boca_nao_mexe", "detalhe": motivo})
        imgs[d["id"]] = (a, f)
        for p in (a, f):
            if p:
                corte[p] = fx
    faltando = {c["desenho_id"] for c in cenas} - set(imgs)
    if faltando:
        raise RuntimeError(f"desenhos ausentes: {sorted(faltando)}")

    wav = os.path.join(tmp, "a44.wav")
    sh("ffmpeg", "-y", "-loglevel", "error", "-i", video, "-vn", "-ac", "1", "-ar", "44100", wav)
    w = wave.open(wav)
    sr = w.getframerate()
    a = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16).astype(np.float32) / 32768
    N = int(round(TOT * FPS))
    hop = sr // FPS
    rms = np.array([np.sqrt(np.mean(a[i * hop:(i + 1) * hop] ** 2)) if (i + 1) * hop <= len(a) else 0 for i in range(N)])
    voz = rms[rms > 0.003]
    fala = np.percentile(voz, 35) if len(voz) else 0.02
    grito = np.percentile(voz, 80) if len(voz) else 0.05
    abre = boca_por_quadro(rms, fala)
    # Quem fala: cena com "falas" ([[ini, fim], ...] em segundos) só abre a boca nesses trechos, que são as
    # falas do personagem desenhado. Fora deles (outra voz, alguém fora da tela) a boca fica fechada.
    for c in cenas:
        if c.get("falas") is None:
            continue
        trechos = [(float(a) - 0.08, float(b) + 0.08) for a, b in c["falas"]]
        for f in range(int(c["ini"] * FPS), min(len(abre), int(c["fim"] * FPS) + 1)):
            t = f / FPS
            if not any(a <= t <= b for a, b in trechos):
                abre[f] = False

    cache = {}
    def img(p):
        if p not in cache:
            im = Image.open(p).convert("RGB")
            topo, base = corte.get(p, (0, 0))
            if topo or base:
                im = im.crop((0, topo, im.width, im.height - base))
            s = max(W * 1.12 / im.width, H * 1.12 / im.height)
            cache[p] = im.resize((int(im.width * s), int(im.height * s)), Image.LANCZOS)
            if len(cache) > 12:
                cache.pop(next(iter(cache)))
        return cache[p]

    def cena(t):
        for c in cenas:
            if c["ini"] <= t < c["fim"]:
                return c
        return cenas[-1] if t >= cenas[-1]["ini"] else cenas[0]

    mudo = os.path.join(tmp, "mudo.mp4")
    ff = subprocess.Popen(["ffmpeg", "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}", "-r", str(FPS), "-i", "-",
                           "-c:v", "libx264", "-preset", "veryfast", "-crf", "18", "-pix_fmt", "yuv420p", mudo], stdin=subprocess.PIPE)
    for f in range(N):
        t = f / FPS
        c = cena(t)
        aberta, fechada = imgs[c["desenho_id"]]
        # quem não está falando na cena fica de boca fechada (se o par de boca deu certo)
        usa = fechada or aberta
        if c.get("boca_mexe") and fechada:
            usa = aberta if abre[f] else fechada
        base = img(usa)
        dt = t - c["ini"]
        z = 1 + 0.03 * dt / max(c["fim"] - c["ini"], 0.1)
        if dt < 0.18:
            z += 0.06 * (1 - dt / 0.18)
        dx = dy = 0
        if c.get("tremer") and rms[f] > grito:
            r1 = math.sin(f * 12.9898) * 43758.5453
            r2 = math.sin(f * 78.233) * 12345.678
            dx = int((r1 - math.floor(r1) - 0.5) * 24)
            dy = int((r2 - math.floor(r2) - 0.5) * 24)
        cw, ch = W * 1.12 / z, H * 1.12 / z
        cx, cy = base.width / 2 + dx, base.height / 2 + dy
        fr = base.crop((int(cx - cw / 2), int(cy - ch / 2), int(cx + cw / 2), int(cy + ch / 2))).resize((W, H), Image.BILINEAR)
        ff.stdin.write(fr.tobytes())
    ff.stdin.close()
    if ff.wait():
        raise RuntimeError("ffmpeg falhou ao gravar os quadros")

    ass = os.path.join(tmp, "leg.ass")
    legenda_ass(e.get("transcricao") or [], cenas, TOT, e.get("estilo_legenda") or {}, e.get("marca_dagua") or {}, ass)
    saida = os.path.join(tmp, "resultado.mp4")
    fontsdir = str(FONTES).replace("\\", "/").replace(":", "\\:")
    ass_f = ass.replace("\\", "/").replace(":", "\\:")
    filtro = f"[1:a]atrim=0:{TOT},asetpts=N/SR/TB,afade=t=out:st={max(TOT - 0.3, 0)}:d=0.3,apad=whole_dur={TOT}[a];[0:v]ass='{ass_f}':fontsdir='{fontsdir}'[v]"
    sh("ffmpeg", "-y", "-loglevel", "error", "-i", mudo, "-i", video, "-filter_complex", filtro, "-map", "[v]", "-map", "[a]",
       "-c:v", "libx264", "-preset", "medium", "-crf", "23", "-c:a", "aac", "-b:a", "160k", "-t", str(TOT), "-movflags", "+faststart", saida)
    # conferência mínima: duração e tela preta
    d = duracao(saida)
    if abs(d - TOT) > 1.0:
        raise RuntimeError(f"duração final {d:.1f}s diferente do esperado {TOT:.1f}s")
    preto = subprocess.run(["ffmpeg", "-i", saida, "-vf", "blackdetect=d=1.0", "-an", "-f", "null", "-"], capture_output=True, text=True, errors="replace").stderr
    if "black_start" in preto:
        raise RuntimeError("tela preta de mais de 1 s no vídeo final")
    up = api("upload-url", {"job_id": job["id"]})
    enviar(up["upload_url"], saida)
    return {"resultado_path": up["resultado_path"], "duracao_s": round(d, 2), "largura": W, "altura": H, "fps": FPS, "avisos": avisos}


# ---------------------------------------------------------------- laço principal
def main():
    inicio = time.time()
    feitos = 0
    while time.time() - inicio < MAX_MIN * 60:
        r = api("pegar", {"tipos": ["transcricao_palavras", "montagem_video_animado"]})
        job = r.get("job")
        if not job:
            log("fila vazia")
            break
        log("job", job["id"], job["tipo"])
        t0 = time.time()
        with tempfile.TemporaryDirectory() as tmp:
            try:
                res = job_transcricao(job, tmp) if job["tipo"] == "transcricao_palavras" else job_montagem(job, tmp)
                api("concluir", {"job_id": job["id"], "status": "pronto", "resultado": res, "custo_usd": 0})
                log("pronto em", round(time.time() - t0), "s")
            except Exception as e:
                traceback.print_exc()
                api("concluir", {"job_id": job["id"], "status": "falhou", "erro": str(e)[:3900], "custo_usd": 0})
        feitos += 1
    log("fim:", feitos, "job(s)")


if __name__ == "__main__":
    main()
