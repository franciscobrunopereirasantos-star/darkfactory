# Montagem do "Animar história" (fase H4): o mesmo vídeo do `animar.py montar` do PC, a partir do formato do site.
# Tudo local e grátis (Pillow + ffmpeg). Nada de fala, crédito ou custo em log: o repositório é público.
#
# Entrada (a mesma do job historia_montar, já com os arquivos baixados em <pasta>):
#   storyboard: {corte_fim_audio_s, correcoes: {"palavra@ini": "certo"}, bipe: [[ini, fim]],
#                cenas: [{id, ini, fim, palavra_amarela, boca_mexe, tremer, humor}]}
#   palavras:   [[palavra, ini, fim], ...] (segundos do trecho)
#   credito:    texto do crédito da fonte (fixo embaixo e no cartão final de 3 s); vazio = sem cartão
#   narrador_recorte (opcional): [x0, y0, x1, y1] de 0 a 1, a parte do desenho do narrador que aparece
# Arquivos em <pasta>: trecho.mp4, cenas/<id>.png, cenas/<id>_b.png (boca fechada), narrador/<expressao>.png
import json, math, os, subprocess, wave
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont

W, H, FPS = 1080, 1920, 30
CARTAO_S = 3.0
RAIZ = Path(__file__).resolve().parent.parent
FONTE_LEG = RAIZ / "cortes_animados" / "fontes" / "ArchivoBlack-Regular.ttf"
FONTE_CRED = RAIZ / "fonts" / "Inter-Bold.otf"
EXPRESSOES = ["falando", "neutro", "feliz", "bravo", "surpreso"]
RECORTE_PADRAO = [0.12, 0.02, 0.88, 0.62]   # narrador da Fábrica: meio corpo centrado; aqui só cabeça e peito
FUNDO_CARTAO = (59, 42, 107)                  # roxo da Fábrica, claro o bastante para não contar como tela preta


class Invalido(Exception):
    """Pedido que não dá para montar (falta imagem, história vazia): não adianta tentar de novo."""


def num_js(x):
    """Número como o JavaScript escreve (3 -> "3", 0.72 -> "0.72"): é assim que o site monta a chave palavra@ini."""
    x = float(x)
    return str(int(x)) if x.is_integer() else repr(x)


def run(*cmd, cwd=None):
    r = subprocess.run([str(c) for c in cmd], cwd=cwd, capture_output=True, text=True, errors="replace")
    if r.returncode:
        raise RuntimeError(f"{cmd[0]} falhou: {(r.stderr or r.stdout)[-800:]}")
    return r.stdout + r.stderr


# ------------------------------------------------------------------ cenas que entram no vídeo
def plano(sb, cartao):
    """Cenas dentro do áudio, coladas e com a última esticada até o fim do áudio. Devolve (cenas, FIM, TOT)."""
    fim = float(sb.get("corte_fim_audio_s") or 0)
    cenas = sorted((dict(c) for c in sb.get("cenas") or [] if float(c["ini"]) < fim - 0.001), key=lambda c: c["ini"])
    if fim <= 0 or not cenas:
        raise Invalido("a história não tem cenas dentro do áudio")
    cenas[0]["ini"] = 0.0
    for a, b in zip(cenas, cenas[1:]):
        a["fim"] = float(b["ini"])
    cenas[-1]["fim"] = fim
    for c in cenas:
        c["ini"], c["fim"] = float(c["ini"]), float(c["fim"])
        c["dur"] = round(c["fim"] - c["ini"], 3)
    return cenas, fim, round(fim + (CARTAO_S if cartao else 0), 3)


# ------------------------------------------------------------------ legenda
def limpa(p):
    return "".join(ch for ch in p.lower() if ch.isalnum())


def ts(s):
    return f"{int(s // 3600)}:{int(s % 3600 // 60):02d}:{s % 60:05.2f}"


def ass_texto(p):
    return p.replace("\\", "").replace("{", "(").replace("}", ")").replace("\n", " ")


def legenda(cenas, palavras, correcoes, credito, fim):
    """Arquivo .ass: blocos de 2 a 4 palavras no alto, palavra amarela da cena em amarelo, crédito fixo embaixo."""
    ws = []
    for p in palavras:
        txt, t = str(p[0]), float(p[1])
        if t >= fim - 0.05:
            break
        txt = correcoes.get(f"{txt}@{num_js(t)}", txt)
        if txt:
            ws.append((txt, t))

    def amarelas(t):
        for c in cenas:
            if c["ini"] <= t < c["fim"]:
                return [limpa(q) for q in (c.get("palavra_amarela") or "").split() if limpa(q)]
        return []

    blocos, cur = [], []
    for p, t in ws:
        if cur and (t - cur[-1][1] > 0.6 or len(cur) >= 4):
            blocos.append(cur)
            cur = []
        cur.append((p, t))
        if p[-1] in ".?!,":
            blocos.append(cur)
            cur = []
    if cur:
        blocos.append(cur)
    juntos = []
    for b in blocos:
        if juntos and len(b) == 1 and len(b[0][0]) <= 3:
            juntos[-1] += b
        else:
            juntos.append(b)

    Y, B = r"{\c&H00E5FF&}", r"{\c&HFFFFFF&}"
    linhas = []
    for j, b in enumerate(juntos):
        ini = b[0][1]
        f = min(juntos[j + 1][0][1] if j + 1 < len(juntos) else fim, b[-1][1] + 1.2)
        k, out = amarelas(ini), []
        for p, _ in b:
            base = limpa(p)
            hit = base and any(base == q or (len(base) > 4 and base in q) or (len(q) > 4 and q in base) for q in k)
            out.append(Y + ass_texto(p).upper() + B if hit else ass_texto(p).upper())
        linhas.append(f"Dialogue: 0,{ts(ini)},{ts(f)},Leg,,0,0,0,,{' '.join(out)}")
    if credito:
        linhas.append(f"Dialogue: 0,{ts(0)},{ts(fim)},Cred,,0,0,0,,{ass_texto(credito)}")
    cab = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {W}
PlayResY: {H}
WrapStyle: 0

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Leg,Archivo Black,80,&H00FFFFFF,&H00FFFFFF,&H00000000,&H64000000,0,0,0,0,100,100,0,0,1,7,3,8,90,90,230,1
Style: Cred,Inter,40,&H96FFFFFF,&H00FFFFFF,&H00000000,&H00000000,-1,0,0,0,100,100,0,0,1,3,0,2,60,60,70,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    return cab + "\n".join(linhas) + "\n", len(linhas)


# ------------------------------------------------------------------ imagens
def busto(arq, recorte, largura):
    """Tira o fundo branco (a partir das bordas) e corta cabeça e peito."""
    im = Image.open(arq).convert("RGB")
    claro = Image.fromarray(((np.array(im.convert("L")) > 235) * 255).astype(np.uint8)).copy()
    w, h = im.size
    for x, y in [(0, 0), (w - 1, 0), (0, h - 1), (w - 1, h - 1), (w // 2, 0), (w // 2, h - 1)]:
        if claro.getpixel((x, y)) == 255:
            ImageDraw.floodfill(claro, (x, y), 128)
    arr = np.array(im.convert("RGBA"))
    arr[..., 3] = np.where(np.array(claro) == 128, 0, 255)
    x0, y0, x1, y1 = recorte
    b = Image.fromarray(arr).crop((int(x0 * w), int(y0 * h), int(x1 * w), int(y1 * h)))
    return b.resize((largura, int(b.height * largura / b.width)), Image.LANCZOS)


def quebra(texto, fonte, largura, draw):
    linhas, cur = [], ""
    for p in texto.split():
        t = (cur + " " + p).strip()
        if draw.textlength(t, font=fonte) <= largura or not cur:
            cur = t
        else:
            linhas.append(cur)
            cur = p
    return linhas + ([cur] if cur else [])


def cartao_final(credito):
    """Cartão de 3 s depois do fim do áudio: fundo roxo e o crédito da fonte, sem desenho de IA."""
    im = Image.new("RGB", (W, H), FUNDO_CARTAO)
    d = ImageDraw.Draw(im)
    for y in range(H):  # leve degradê para não ficar chapado
        k = y / H
        d.line([(0, y), (W, y)], fill=tuple(int(c * (1.15 - 0.3 * k)) for c in FUNDO_CARTAO))
    titulo = ImageFont.truetype(str(FONTE_LEG), 64)
    corpo = ImageFont.truetype(str(FONTE_CRED), 58)
    ls = quebra(credito, corpo, W - 180, d)
    alt = 90 + 40 + len(ls) * 76
    y = (H - alt) // 2
    t = "HISTÓRIA ORIGINAL"
    d.text(((W - d.textlength(t, font=titulo)) / 2, y), t, font=titulo, fill=(255, 229, 0))
    y += 130
    for l in ls:
        d.text(((W - d.textlength(l, font=corpo)) / 2, y), l, font=corpo, fill="white")
        y += 76
    return im


# ------------------------------------------------------------------ montar
def montar(entrada, pasta, saida):
    """Monta o vídeo 1080x1920. Devolve um resumo só com números (vai para o log e para o resultado do job)."""
    pasta = Path(pasta)
    sb = entrada.get("storyboard") or {}
    credito = (entrada.get("credito") or "").strip()
    cenas, FIM, TOT = plano(sb, bool(credito))
    palavras = entrada.get("palavras") or []
    correcoes = {k: v for k, v in (sb.get("correcoes") or {}).items() if isinstance(v, str)}
    trecho = pasta / "trecho.mp4"
    if not trecho.exists():
        raise Invalido("falta o trecho do vídeo")
    faltam = [c["id"] for c in cenas if not (pasta / "cenas" / f"{c['id']}.png").exists()]
    if faltam:
        raise Invalido(f"faltam as imagens de {len(faltam)} cena(s): {', '.join(faltam[:8])}")
    N = int(round(TOT * FPS))
    N_FIM = int(round(FIM * FPS))

    ass, n_leg = legenda(cenas, palavras, correcoes, credito, FIM)
    (pasta / "legendas.ass").write_text(ass, encoding="utf-8")

    # volume por quadro: manda na boca, no narrador e na tremida
    wav = pasta / "_vol.wav"
    run("ffmpeg", "-y", "-loglevel", "error", "-i", trecho, "-vn", "-ac", "1", "-ar", "16000", wav)
    w = wave.open(str(wav))
    sr = w.getframerate()
    au = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16).astype(np.float32) / 32768
    w.close()
    hop = sr // FPS
    rms = np.zeros(N)
    for i in range(min(N, len(au) // hop)):
        rms[i] = np.sqrt(np.mean(au[i * hop:(i + 1) * hop] ** 2))
    rms[N_FIM:] = 0
    bipes = [(float(a), min(float(b), FIM)) for a, b in (sb.get("bipe") or []) if float(a) < FIM and float(b) > float(a)]
    for b0, b1 in bipes:
        rms[int(b0 * FPS):int(b1 * FPS)] = 0.2
    com_som = rms[rms > 0.003]
    fala = float(np.percentile(com_som, 35)) if len(com_som) else 0.02
    grito = float(np.percentile(com_som, 80)) if len(com_som) else 1.0

    bustos = {}
    rec = entrada.get("narrador_recorte") or RECORTE_PADRAO
    for e in EXPRESSOES:
        p = pasta / "narrador" / f"{e}.png"
        if p.exists():
            bustos[e] = busto(p, rec, 430)
    if bustos and not {"falando", "neutro"} <= set(bustos):
        bustos = {}  # sem as duas básicas o narrador piscaria: fica de fora

    cache = {}

    def img(p):
        if p not in cache:
            im = Image.open(p).convert("RGB")
            s = max(W * 1.12 / im.width, H * 1.12 / im.height)
            cache[p] = im.resize((int(im.width * s) + 1, int(im.height * s) + 1), Image.LANCZOS)
            if len(cache) > 12:
                cache.pop(next(iter(cache)))
        return cache[p]

    def cena_em(t):
        for c in cenas:
            if c["ini"] <= t < c["fim"]:
                return c
        return cenas[-1]

    cartao = cartao_final(credito) if credito else None
    mudo = pasta / "_mudo.mp4"
    ff = subprocess.Popen(["ffmpeg", "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "rgb24",
                           "-s", f"{W}x{H}", "-r", str(FPS), "-i", "-", "-c:v", "libx264", "-preset", "veryfast",
                           "-crf", "18", "-pix_fmt", "yuv420p", str(mudo)], stdin=subprocess.PIPE)
    trocas, ultima, humor_ant, t_humor, bocas = 0, None, None, -9.0, 0
    for f in range(N):
        t = f / FPS
        if f >= N_FIM and cartao is not None:
            dt = t - FIM  # cartão entra com um pulo curto que freia
            z = 1 + 0.05 * (1 - min(dt / 0.25, 1)) ** 3
            fr = cartao if z <= 1.0005 else cartao.resize((int(W * z), int(H * z)), Image.BILINEAR).crop(
                (int((W * z - W) / 2), int((H * z - H) / 2), int((W * z - W) / 2) + W, int((H * z - H) / 2) + H))
            ff.stdin.write(fr.tobytes())
            continue
        c = cena_em(t)
        A = pasta / "cenas" / f"{c['id']}.png"
        Bf = pasta / "cenas" / f"{c['id']}_b.png"
        falando = rms[f - f % 2] > fala       # troca no máximo a cada 2 quadros, para não piscar
        usa_b = bool(c.get("boca_mexe")) and Bf.exists() and not falando
        bocas += usa_b
        base = img(Bf if usa_b else A)
        dt = t - c["ini"]
        z = 1 + 0.03 * dt / max(c["dur"], 0.1)            # zoom lento da cena
        if dt < 0.22:                                      # pulo na entrada, freando
            z += 0.06 * (1 - dt / 0.22) ** 3
        dx = dy = 0
        if c.get("tremer") and rms[f] > grito:
            r1, r2 = math.sin(f * 12.9898) * 43758.5453, math.sin(f * 78.233) * 12345.678
            dx, dy = int((r1 - math.floor(r1) - 0.5) * 24), int((r2 - math.floor(r2) - 0.5) * 24)
        cw, ch = W * 1.12 / z, H * 1.12 / z
        cx, cy = base.width / 2 + dx, base.height / 2 + dy
        fr = base.crop((int(cx - cw / 2), int(cy - ch / 2), int(cx + cw / 2), int(cy + ch / 2))).resize((W, H), Image.BILINEAR)
        if bustos:
            humor = c.get("humor") if c.get("humor") in bustos else "neutro"
            if humor != humor_ant:
                humor_ant, t_humor = humor, t
            e = "falando" if falando else humor
            b = bustos[e]
            pulo = int(26 * (1 - min((t - t_humor) / 0.25, 1)) ** 3)  # pulinho que freia quando o humor muda
            fr.paste(b, (W - b.width - 20, H - b.height - 170 - pulo), b)
            if e != ultima:
                trocas, ultima = trocas + 1, e
        ff.stdin.write(fr.tobytes())
    ff.stdin.close()
    if ff.wait():
        raise RuntimeError("ffmpeg falhou ao gravar os quadros")

    af = f"[1:a]atrim=0:{FIM},asetpts=N/SR/TB"
    for b0, b1 in bipes:
        af += f",volume=enable='between(t,{b0},{b1})':volume=0"
    af += f",afade=t=out:st={max(FIM - 0.3, 0)}:d=0.3,apad=whole_dur={TOT}[v0]"
    mix = "[v0]"
    for i, (b0, b1) in enumerate(bipes):
        af += (f";sine=f=1000:d={b1 - b0},volume=0.18,adelay={int(b0 * 1000)}|{int(b0 * 1000)},"
               f"apad=whole_dur={TOT}[bp{i}]")
        mix += f"[bp{i}]"
    # as duas fontes (legenda e crédito) vão para uma pasta só, ao lado da legenda (caminho relativo: sem ":" do Windows)
    import shutil
    (pasta / "_fontes").mkdir(exist_ok=True)
    for fo in (FONTE_LEG, FONTE_CRED):
        shutil.copy(fo, pasta / "_fontes" / fo.name)
    af += f";{mix}amix=inputs={1 + len(bipes)}:normalize=0[a];[0:v]ass=legendas.ass:fontsdir=_fontes[v]"
    run("ffmpeg", "-y", "-loglevel", "error", "-i", "_mudo.mp4", "-i", "trecho.mp4", "-filter_complex", af,
        "-map", "[v]", "-map", "[a]", "-c:v", "libx264", "-preset", "medium", "-crf", "20", "-c:a", "aac",
        "-b:a", "192k", "-t", str(TOT), "-movflags", "+faststart", Path(saida).resolve(), cwd=pasta)
    mudo.unlink(missing_ok=True)
    wav.unlink(missing_ok=True)
    return {"duracao_s": TOT, "fim_audio_s": FIM, "cenas": len(cenas), "linhas_legenda": n_leg,
            "quadros_boca_fechada": int(bocas), "narrador": bool(bustos), "trocas_narrador": trocas,
            "cartao_final": cartao is not None, "bipes": len(bipes)}


# ------------------------------------------------------------------ conferências antes de entregar
def conferir(video, tot):
    """Sem tela preta, duração certa e áudio presente. Devolve a lista de problemas (vazia = ok)."""
    problemas = []
    try:
        dur = float(run("ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", video).strip())
    except (ValueError, RuntimeError):
        return ["não consegui medir a duração do vídeo montado"]
    if abs(dur - tot) > 0.25:
        problemas.append(f"duração {dur:.2f} s, esperada {tot:.2f} s")
    if not run("ffprobe", "-v", "error", "-select_streams", "a", "-show_entries", "stream=index", "-of", "csv=p=0", video).strip():
        problemas.append("o vídeo montado saiu sem áudio")
    preto = run("ffmpeg", "-v", "info", "-i", video, "-vf", "blackdetect=d=0.4:pix_th=0.10", "-an", "-f", "null", "-")
    if "black_start" in preto:
        problemas.append("o vídeo montado tem tela preta")
    vol = run("ffmpeg", "-v", "info", "-i", video, "-af", "volumedetect", "-vn", "-f", "null", "-")
    for l in vol.splitlines():
        if "mean_volume" in l:
            try:
                if float(l.split(":")[1].split("dB")[0]) < -55:
                    problemas.append("o áudio do vídeo montado está mudo")
            except ValueError:
                pass
    return problemas


if __name__ == "__main__":  # teste local: python montar.py <pasta com entrada.json e arquivos> [saida.mp4]
    import sys
    p = Path(sys.argv[1])
    out = sys.argv[2] if len(sys.argv) > 2 else str(p / "video.mp4")
    r = montar(json.loads((p / "entrada.json").read_text(encoding="utf-8")), p, out)
    print(json.dumps(r), conferir(out, r["duracao_s"]))
