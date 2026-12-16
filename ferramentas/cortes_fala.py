"""Corte automático de falas de clipes com voz nativa (LTX).

Entrada: JSON (lista) com {"id", "url", "texto"}. Para cada clipe:
transcreve com faster-whisper (palavras com tempo), acha a primeira
ocorrência completa da frase esperada e devolve o trecho [ini, fim]
que contém a fala uma vez só, sem sobra da repetição.

Saída: uma linha por clipe: CORTE|id|ini|fim|confianca|ouvido
Não imprime chave nem custo (repositório público).
"""
import difflib
import json
import os
import re
import subprocess
import sys
import tempfile
import unicodedata
import urllib.request


def norm(p):
    p = unicodedata.normalize("NFKD", p.lower())
    p = "".join(c for c in p if not unicodedata.combining(c))
    return re.sub(r"[^a-z0-9]", "", p)


def palavras(texto):
    return [w for w in (norm(x) for x in texto.split()) if w]


def silencios(wav):
    r = subprocess.run(["ffmpeg", "-nostdin", "-i", wav, "-af", "silencedetect=noise=-35dB:d=0.08", "-f", "null", "-"],
                       capture_output=True, text=True)
    ini = [float(x) for x in re.findall(r"silence_start: ([\d.]+)", r.stderr)]
    fim = [float(x) for x in re.findall(r"silence_end: ([\d.]+)", r.stderr)]
    return list(zip(ini, fim + [None] * (len(ini) - len(fim))))


def melhor_janela(esperado, ouvidas):
    """Primeira janela de palavras ouvidas que cobre a frase esperada (similaridade >= 0,75)."""
    n = len(esperado)
    if not n or not ouvidas:
        return None
    alvo = " ".join(esperado)
    melhor = None
    for i in range(len(ouvidas)):
        for tam in range(max(1, n - 2), n + 3):
            j = i + tam
            if j > len(ouvidas):
                break
            s = difflib.SequenceMatcher(None, alvo, " ".join(w["n"] for w in ouvidas[i:j])).ratio()
            if melhor is None or s > melhor[0] + 1e-9:
                melhor = (s, i, j)
        # primeira ocorrência boa basta: a repetição vem depois
        if melhor and melhor[0] >= 0.9 and melhor[1] == i:
            break
    return melhor if melhor and melhor[0] >= 0.75 else None


def cortar(modelo, item, pasta):
    mp4 = os.path.join(pasta, f"{item['id']}.mp4")
    wav = os.path.join(pasta, f"{item['id']}.wav")
    urllib.request.urlretrieve(item["url"], mp4)
    subprocess.run(["ffmpeg", "-nostdin", "-y", "-i", mp4, "-vn", "-ac", "1", "-ar", "16000", wav], capture_output=True, check=True)
    dur = float(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", wav],
                               capture_output=True, text=True).stdout.strip() or 0)
    import numpy as np
    bruto = subprocess.run(["ffmpeg", "-nostdin", "-i", wav, "-f", "s16le", "-ac", "1", "-ar", "16000", "-"], capture_output=True, check=True).stdout
    audio = np.frombuffer(bruto, np.int16).astype(np.float32) / 32768.0
    segs, _ = modelo.transcribe(audio, language="pt", word_timestamps=True, vad_filter=False, beam_size=5,
                                condition_on_previous_text=False)
    ouvidas = [{"n": norm(w.word), "w": w.word.strip(), "s": w.start, "e": w.end} for s in segs for w in (s.words or []) if norm(w.word)]
    texto_ouvido = " ".join(w["w"] for w in ouvidas)
    # envelope de energia (dB, janelas de 20 ms) para refinar cortes fora daqui
    jan = 320
    blocos = audio[: len(audio) // jan * jan].reshape(-1, jan)
    db = 20 * np.log10(np.sqrt((blocos ** 2).mean(axis=1)) + 1e-6)
    print("ENERGIA|" + item["id"] + "|" + ",".join(str(int(round(x))) for x in db), flush=True)
    print("PALAVRAS|" + item["id"] + "|" + json.dumps([[w["w"], round(w["s"], 2), round(w["e"], 2)] for w in ouvidas], ensure_ascii=False), flush=True)
    jan = melhor_janela(palavras(item["texto"]), ouvidas)
    if not jan:
        return None, 0.0, texto_ouvido, dur
    conf, i, j = jan
    primeira, ultima = ouvidas[i], ouvidas[j - 1]
    seguinte = ouvidas[j] if j < len(ouvidas) else None
    ini = max(0.0, primeira["s"] - 0.12)
    if seguinte:
        fim = min(ultima["e"] + 0.15, seguinte["s"] - 0.05)
        if fim - ultima["e"] < 0.05:
            fim = (ultima["e"] + seguinte["s"]) / 2
        limite = seguinte["s"]
    else:
        fim = min(dur, ultima["e"] + 0.25)
        limite = dur
    # silêncio entre o fim da frase e a próxima palavra: cortar no meio dele
    for a, b in silencios(wav):
        b = b if b is not None else dur
        if a >= ultima["e"] - 0.05 and a < limite:
            fim = min((a + min(b, limite)) / 2, a + 0.2) if seguinte else min(dur, a + 0.2)
            break
    fim = max(fim, ultima["e"] + 0.03)
    return (round(ini, 2), round(min(fim, dur), 2)), round(conf, 2), texto_ouvido, dur


def main():
    itens = json.loads(sys.argv[1] if len(sys.argv) > 1 else sys.stdin.read())
    from faster_whisper import WhisperModel
    modelo = WhisperModel(os.environ.get("WHISPER_MODELO", "medium"), device="cpu", compute_type="int8")
    with tempfile.TemporaryDirectory() as pasta:
        for item in itens:
            try:
                corte, conf, ouvido, dur = cortar(modelo, item, pasta)
                if corte:
                    print(f"CORTE|{item['id']}|{corte[0]}|{corte[1]}|{conf}|{dur:.2f}|{ouvido}", flush=True)
                else:
                    print(f"FALHOU|{item['id']}|||0|{dur:.2f}|{ouvido}", flush=True)
            except Exception as e:  # noqa: BLE001
                print(f"ERRO|{item['id']}|{str(e)[:160]}", flush=True)


if __name__ == "__main__":
    main()
