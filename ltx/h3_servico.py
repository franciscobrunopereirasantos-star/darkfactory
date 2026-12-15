# Serviço do MiniMax H3 (vídeo) dentro do WanGP, num processo e ambiente Python próprios.
# O servidor_gpu.py manda um pedido JSON por linha no stdin e lê a resposta (linha que começa com "##H3 ") no stdout.
# O modelo fica carregado entre um clipe e outro; para liberar a placa, o servidor encerra este processo.
# Chamada igual à da rodada 2 (ferramentas-gratis/benchmark-video-kaggle/rodar_rodada2.py): WanGP commit 55ec6a3,
# modelo minimax_h3_fl2va_hyperflow (6 passos), image_start, video_length em segundos.
import json, os, sys, time, traceback

RAIZ = os.environ.get("WANGP_DIR", "/root/work/Wan2GP")
SAIDA = os.environ.get("H3_SAIDA", "/root/work/h3_saida")
MODELO = "minimax_h3_fl2va_hyperflow"


def responder(d):
    sys.stdout.write("##H3 " + json.dumps(d, ensure_ascii=False) + "\n")
    sys.stdout.flush()


ASR_MODELO = "openai/whisper-large-v3-turbo"
_asr = None


def transcrever(wav):
    """Fala de um clipe (WAV 16 kHz mono, extraído pelo servidor) em português, com o Whisper na própria placa.
    O modelo (~1,6 GB) é baixado e carregado no 1º uso e fica na memória enquanto este processo viver."""
    global _asr
    import wave
    import numpy as np
    import torch
    from transformers import pipeline
    if _asr is None:
        _asr = pipeline("automatic-speech-recognition", model=ASR_MODELO, torch_dtype=torch.float16, device="cuda:0")
    with wave.open(wav, "rb") as w:
        sr = w.getframerate()
        onda = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16).astype(np.float32) / 32768.0
    r = _asr({"raw": onda, "sampling_rate": sr}, generate_kwargs={"language": "portuguese", "task": "transcribe"})
    return str(r.get("text") or "").strip()


def main():
    os.chdir(RAIZ)
    sys.path.insert(0, RAIZ)
    os.makedirs(SAIDA, exist_ok=True)
    from shared.api import init
    sessao = init(root=RAIZ, output_dir=SAIDA)
    responder({"pronto": True})
    for linha in sys.stdin:
        if not linha.strip():
            continue
        p = json.loads(linha)
        t = time.time()
        if p.get("cmd") == "transcrever":
            try:
                responder({"ok": True, "texto": transcrever(p["wav"]), "segundos": round(time.time() - t, 1), "modelo": ASR_MODELO})
            except Exception as e:  # noqa
                responder({"ok": False, "erro": f"{type(e).__name__}: {e}"[:1500]})
            continue
        passo1 = None
        try:
            d = sessao.get_default_settings(MODELO)
            d.update(model_type=MODELO, resolution=p["resolucao"], video_length=f"{int(p['duracao_s'])}s",
                     seed=int(p["seed"]), image_start=p["imagem"], prompt=p["prompt"])
            passos = d.get("num_inference_steps")
            job = sessao.submit_task(d)
            for ev in job.events.iter(timeout=1):
                if ev.kind == "progress" and getattr(ev.data, "current_step", None) and passo1 is None:
                    passo1 = time.time() - t
                    responder({"progresso": f"passo 1 em {passo1:.0f} s"})
            r = job.result()
            arqs = [str(x) for x in r.generated_files if str(x).endswith(".mp4")]
            if not (r.success and arqs):
                raise RuntimeError("WanGP não gerou o vídeo: " + "; ".join(e.message for e in r.errors)[:1500])
            responder({"ok": True, "arquivo": max(arqs, key=os.path.getmtime), "segundos": round(time.time() - t, 1),
                       "ate_passo1_s": round(passo1 or 0, 1), "passos": passos, "modelo": MODELO})
        except Exception as e:  # noqa
            responder({"ok": False, "erro": f"{type(e).__name__}: {e}"[:1500], "trace": traceback.format_exc()[-1500:]})


if __name__ == "__main__":
    main()
