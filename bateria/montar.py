# Bateria 14/12 (só montagem, sem GPU): baixa imagens e clipes prontos, junta as 5 cenas de cada combinação
# (corte seco, sem legenda, trilha ou efeito, todas em 720x1280/24 fps) e empacota tudo num artefato do GitHub.
# Entrada: bateria/manifesto.json = {"imagens": {id: url}, "clipes": {id: url}, "videos": {nome: [id_clipe x5]}}
import json, os, subprocess, sys, urllib.request
man = json.load(open(sys.argv[1]))
SAIDA = sys.argv[2]
for p in ("imagens", "clipes", "videos"):
    os.makedirs(os.path.join(SAIDA, p), exist_ok=True)


def baixar(url, dest):
    if not os.path.exists(dest):
        urllib.request.urlretrieve(url, dest)


for i, u in man["imagens"].items():
    baixar(u, os.path.join(SAIDA, "imagens", f"{i}.png"))
for c, u in man["clipes"].items():
    baixar(u, os.path.join(SAIDA, "clipes", f"{c}.mp4"))
for nome, ids in man.get("videos", {}).items():
    partes = []
    for k, c in enumerate(ids):
        n = f"/tmp/n_{nome}_{k}.mp4"
        # normaliza só o formato (mesmo tamanho, 24 fps, áudio estéreo 48 kHz); nada é cortado nem esticado:
        # todos os clipes já saem da Fábrica em 720x1280
        subprocess.run(["ffmpeg", "-nostdin", "-y", "-loglevel", "error", "-i", os.path.join(SAIDA, "clipes", f"{c}.mp4"),
                        "-vf", "scale=720:1280:flags=lanczos,setsar=1,fps=24,format=yuv420p", "-c:v", "libx264", "-crf", "16",
                        "-preset", "medium", "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-ac", "2", n], check=True)
        partes.append(n)
    lista = f"/tmp/lista_{nome}.txt"
    open(lista, "w").write("\n".join(f"file '{p}'" for p in partes))
    subprocess.run(["ffmpeg", "-nostdin", "-y", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", lista, "-c", "copy",
                    "-movflags", "+faststart", os.path.join(SAIDA, "videos", f"{nome}.mp4")], check=True)
    d = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0",
                        os.path.join(SAIDA, "videos", f"{nome}.mp4")], capture_output=True, text=True).stdout.strip()
    print(f"{nome}.mp4: {float(d):.1f} s")
print("FIM", len(man["imagens"]), "imagens,", len(man["clipes"]), "clipes,", len(man.get("videos", {})), "vídeos")
