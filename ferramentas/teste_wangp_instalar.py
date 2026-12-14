# Roda a instalação do WanGP exatamente como o pod (H3Video.instalar do servidor_gpu.py) num runner sem GPU
# e importa o código do H3 (onde a prova de 14/12 quebrou: torchaudio incompatível).
import os, subprocess, sys, types
src = open("ltx/servidor_gpu.py").read()
ini, fim = src.index("    def instalar(self, job_id):\n        if os.path.isfile(os.path.join(self.venv"), src.index("    def ligar(self):\n        import queue")
corpo = src[ini:fim]
ns = {"os": os, "sys": sys, "time": __import__("time"), "subprocess": subprocess}
exec(src[src.index("def rodar("):src.index("class MemoriaMax")], ns)
ns.update(WANGP_COMMIT=src.split('WANGP_COMMIT = "')[1].split('"')[0], TORCH_CU126="https://download.pytorch.org/whl/cu126",
          TORCH_CU128="https://download.pytorch.org/whl/cu128", garantir_espaco=lambda *a, **k: None)
class SinalDownload:
    def __init__(self, *a): pass
    def __enter__(self): return self
    def __exit__(self, *a): return False
ns["SinalDownload"] = SinalDownload
exec("class H3:\n" + corpo, ns)
h = ns["H3"](); h.dir, h.venv = "/tmp/w/Wan2GP", "/tmp/w/wangp-venv"; os.makedirs("/tmp/w", exist_ok=True)
t = __import__("time").time(); h.instalar("teste"); print(f"instalado em {__import__('time').time()-t:.0f} s")
py = os.path.join(h.venv, "bin", "python")
r = subprocess.run([py, "-c", "import sys; sys.path.insert(0,'.'); import torch, torchaudio, torchvision; print('torch', torch.__version__, 'torchaudio', torchaudio.__version__, 'torchvision', torchvision.__version__); import models.minimax_h3.dialogue, models.minimax_h3.minimax_h3_handler; print('IMPORT H3 OK')"],
                   cwd=h.dir, capture_output=True, text=True)
print(r.stdout[-2000:], r.stderr[-3000:])
sys.exit(0 if "IMPORT H3 OK" in r.stdout else 1)
