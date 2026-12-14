# Teste sem GPU: as receitas de imagem (ltx/receitas_imagem.py) batem com os nós do ComfyUI v0.48.0 de verdade (rodando em CPU).
import json, sys, time, urllib.request
sys.path.insert(0, "ltx")
import receitas_imagem as R
URL = "http://127.0.0.1:8188"
for _ in range(120):
    try:
        info = json.loads(urllib.request.urlopen(URL + "/object_info", timeout=60).read()); break
    except Exception:
        time.sleep(2)
else:
    sys.exit("ComfyUI não subiu")
grafos = [R.receita(m, "texto", [f"r{i}.png" for i in range(n)], 1412, 768, 1344) for m in R.MODELOS for n in (0, 1, 2, 3)]
ruins = R.conferir_nos(info, grafos)
print(f"{len(grafos)} receitas conferidas contra {len(info)} nós")
print("RESULTADO:", "OK" if not ruins else "FALHAS: " + "; ".join(ruins))
sys.exit(1 if ruins else 0)
