"""Testes da C4 (qualidade), sem fábrica e sem chamada paga. Só dados sintéticos: nenhum vídeo ou fala de cliente.
Uso: python cortes_animados/teste_qualidade.py  (precisa de ffmpeg; o teste de OCR pula sem tesseract)"""
import json, os, shutil, subprocess, sys, tempfile
from pathlib import Path

AQUI = Path(__file__).resolve().parent
sys.path.insert(0, str(AQUI))
sys.path.insert(0, str(AQUI / "animar"))
os.environ.setdefault("CA_SIMULADO", tempfile.mkdtemp())
import worker  # noqa: E402
import layout  # noqa: E402
import kit  # noqa: E402

falhas = []


def confere(cond, msg):
    print(("ok   " if cond else "FALHA ") + msg)
    if not cond:
        falhas.append(msg)


# 1) recorte sem distorção: em pé e deitado, nos dois tamanhos do animado
for (W, H) in ((576, 1024), (1080, 1920), (1920, 1080), (1280, 720)):
    for (aw, ah) in ((1080, 1152), (1000, 588)):
        for lay in ({"tipo": "inteiro"}, {"tipo": "um", "cx": .3}):
            cw, ch, x, y, _ = worker.recorte_pessoa(lay, W, H, aw, ah)
            dist = abs((cw / ch) / (aw / ah) - 1)
            confere(dist < .01 and 0 <= x <= W - cw and 0 <= y <= H - ch,
                    f"recorte {W}x{H} -> {aw}x{ah} {lay['tipo']}: distorção {dist * 100:.2f}%")
# em pé com legenda gravada a 70% da altura: o quadro termina antes dela, mesmo com o rosto baixo
cw, ch, x, y, com = worker.recorte_pessoa({"tipo": "inteiro"}, 576, 1024, 1080, 1152, cy=.5, faixa=[.68, .74])
confere(not com and y + ch <= .68 * 1024 + 2, f"em pé, rosto baixo e legenda a 68%: quadro y {y}..{y + ch}, legenda fora")
# deitado com legenda embaixo: fecha o quadro acima da legenda sem distorcer
cw, ch, x, y, com = worker.recorte_pessoa({"tipo": "um", "cx": .5}, 1920, 1080, 1080, 1152, faixa=[.82, .88])
confere(not com and abs((cw / ch) / (1080 / 1152) - 1) < .01, f"deitado com legenda a 82%: quadro {cw}x{ch}, legenda fora")

# 2) vídeo real em pé passando pelo ffmpeg: o rosto (círculo) continua redondo
tmp = tempfile.mkdtemp()
fonte = os.path.join(tmp, "empe.mp4")
subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "color=c=white:s=576x1024:d=2:r=30", "-vf",
                "drawbox=x=188:y=150:w=200:h=200:c=black:t=fill", "-pix_fmt", "yuv420p", fonte], check=True)
saida = os.path.join(tmp, "div.mp4")
worker.video_pessoa(fonte, 576, 1024, 0, 2, [[0, 2, {"tipo": "inteiro"}]], [], [], 1080, 1152, saida, tmp)
q = os.path.join(tmp, "q.png")
subprocess.run(["ffmpeg", "-v", "error", "-y", "-ss", "1", "-i", saida, "-frames:v", "1", q], check=True)
import cv2  # noqa: E402
im = cv2.imread(q, cv2.IMREAD_GRAYSCALE)
ys, xs = (im < 100).nonzero()
razao = (xs.max() - xs.min() + 1) / (ys.max() - ys.min() + 1)
confere(abs(razao - 1) < .02, f"quadrado da fonte em pé continua quadrado no modo dividida (razão {razao:.3f})")

# 3) ícones novos
for n in ("caranguejo", "balde"):
    confere(n in kit.ICONES and kit.ICONES[n]().startswith("<"), f"ícone {n} no kit")

for txt, cai in (("BOLSA CAIU", True), ("RECESSÃO", True), ("BOLSA SUBIU", False), ("CAIXA", False), (None, False)):
    confere(kit.fala_de_queda(txt) is cai, f"gráfico com rótulo {txt}: {'descendo' if cai else 'subindo'}")

# 4) roteiro simulado com os problemas do teste: carimbo sobre rótulo, ícone sobre o rosto no modo pessoa,
#    ícone inexistente e número com sufixo grudado
rot = {
    "modos": [{"ini": 0, "fim": 6, "modo": "dividida"}, {"ini": 6, "fim": 12, "modo": "pessoa"}],
    "cenas": [
        {"ini": 0, "fim": 6, "etiqueta": {"texto": "A LIÇÃO"},
         "carimbo": {"t": 2, "texto": "FRASE DE EFEITO", "x": 540, "y": 820},
         "numero": {"t": 1, "valor": 5, "sufixo": "LITROS", "tam": 190, "y": 580},
         "elementos": [{"tipo": "boneco", "x": 280, "y": 700, "tam": 280, "entra": .5, "rotulo": "PERSONAGEM A",
                        "estilo": {"roupa": "#3b7dd8"}},
                       {"tipo": "boneco", "x": 760, "y": 720, "tam": 240, "entra": 1, "rotulo": "PERSONAGEM B",
                        "estilo": {"roupa": "#d6262b"}}]},
        {"ini": 6, "fim": 12, "etiqueta": {"texto": "PRESTA ATENÇÃO"},
         "elementos": [{"tipo": "icone", "nome": "alerta", "x": 300, "y": 680, "tam": 240, "entra": 7, "rotulo": "AVISO"},
                       {"tipo": "icone", "nome": "caranguejo", "x": 540, "y": 480, "tam": 120, "entra": 8}]},
    ]}
antes = layout.conflitos(rot)
confere(len(antes) >= 2, f"conflitos achados no roteiro simulado: {len(antes)}")
novo, aj = layout.arrumar(rot)
confere(layout.conflitos(novo) == [], f"sem conflito depois do conserto ({len(aj)} ajuste(s))")
for a in aj:
    print("     ", a)
c2 = novo["cenas"][1]
dentro = [e for e in c2["elementos"] if layout._cruza(layout.Item(e["tipo"], e, 0).caixas()[0], layout.QUADRO)]
confere(not dentro, "modo pessoa: nenhum elemento dentro do quadro do vídeo")
confere(novo["cenas"][0].get("carimbo") is not None, "cena 1: o carimbo ficou (movido, não tirado)")
erros = worker.conferir_roteiro({"modos": rot["modos"], "cenas": [{"ini": 0, "fim": 3, "elementos": [
    {"tipo": "icone", "nome": "polvo", "x": 500, "y": 600}]}]}, 12)
confere(any("polvo" in e for e in erros), "ícone inexistente é recusado antes do render")
confere(layout.sufixo("LITROS") == " LITROS" and layout.sufixo("MIN") == " MIN" and layout.sufixo("%") == "%",
        "sufixo do número com espaço (5 LITROS, 20 MIN, 30%)")

# 4a) tela dividida em 60% pessoa e 40% animação: a cena compacta cabe na parte de cima
import math  # noqa: E402
confere(layout.PESSOA_TOPO + layout.PESSOA_ALT == 1920 and layout.PESSOA_ALT == .6 * 1920, "dividida: pessoa com 60% da tela")
c1 = novo["cenas"][0]
confere(c1.get("compacta") is True and not c2.get("compacta"), "só a cena da tela dividida é compacta")
base = max(it.caixas()[0][3] for it in layout.pecas(novo, c1)[0])
na_tela = layout.TOPO_COMPACTO + (base - layout.ETIQ_TOPO) * layout.ESCALA
confere(na_tela <= layout.FUNDO["dividida"] + 1, f"cena compacta termina em y={na_tela:.0f}, acima da legenda")
confere(layout.arrumar(novo)[0]["cenas"] == novo["cenas"], "arrumar de novo não muda nada")
dois = {"tipo": "dois", "rostos": [{"cx": .2, "tam": .3}, {"cx": .8, "tam": .3}]}
cw, ch, x, y, _ = worker.recorte_pessoa(dois, 1920, 1080, 1080, 1152)
confere(x <= .2 * 1920 - 160 and x + cw >= .8 * 1920 + 160, f"duas pessoas longe: as duas no quadro ({cw}x{ch})")

# 4b) rosto alto em vídeo em pé: queixo dentro do quadro nos dois modos; etiqueta comprida em uma linha
for (aw, ah) in ((1080, 1152), (1000, 588)):
    for r in ((.05, .42), (.30, .55), (.10, .30)):
        cw, ch, x, y, com = worker.recorte_pessoa({"tipo": "inteiro"}, 576, 1024, aw, ah, cy=sum(r) / 2, faixa=[.79, .85], rosto=r)
        confere(y <= r[0] * 1024 + 2 and y + ch >= r[1] * 1024 - 2 and not com and 0 <= y <= 1024 - ch,
                f"rosto {r} em {aw}x{ah}: quadro y {y}..{y + ch} mostra o rosto inteiro")
        falta = worker.falta_em_cima(r, 1024)
        livre = r[0] * 1024 - y + falta  # espaço acima do cabelo, contando o fundo desfocado
        confere(livre >= worker.RESPIRO * (r[1] - r[0]) * 1024 - 2, f"rosto {r} em {aw}x{ah}: {livre:.0f} px livres acima do cabelo")
confere(worker.falta_em_cima((.30, .55), 1024) == 0 and worker.falta_em_cima((-.02, .44), 1024) > 0,
        "só completa em cima quando a gravação não tem espaço")
# 4c) "sem a nossa legenda": no animado ela só sai onde a gravada aparece; nunca fica faixa vazia
ms = worker.modos_sem_legenda
confere(ms(False, False, True, [.79, .85]) == [], "pediu sem legenda, gravada fora do quadro: a nossa entra")
confere(ms(True, False, False, [.79, .85]) == ["dividida"], "gravada aparece num modo: a nossa sai só nele")
confere(ms(False, False, True, None) == ["dividida", "pessoa"], "pediu sem legenda e não há gravada: respeita")
confere(ms(False, False, False, None) == [], "pedido normal: legenda em todos os modos")
amostra = [[t / 2, [[.45, .23, .4, .32]]] for t in range(8)]
alto = os.path.join(tmp, "alto.mp4")
worker.video_pessoa(fonte, 576, 1024, 0, 2, [[0, 2, {"tipo": "inteiro"}]], [], [], 1000, 588, alto, tmp, amostra)
confere(worker.sonda(alto)[:2] == (1000, 588), "rosto alto: vídeo sai no tamanho do quadro, com lados desfocados")
subprocess.run(["ffmpeg", "-v", "error", "-y", "-ss", "1", "-i", alto, "-frames:v", "1", q], check=True)
im = cv2.imread(q, cv2.IMREAD_GRAYSCALE)
ys, xs = (im < 60).nonzero()
razao = (xs.max() - xs.min() + 1) / (ys.max() - ys.min() + 1)
confere(abs(razao - 1) < .03, f"rosto alto: quadrado continua quadrado (razão {razao:.3f})")
try:
    from PIL import ImageFont
except ImportError:
    ImageFont = None
    print("medida da letra pelo cálculo: sem Pillow")
for txt in ("A LIÇÃO", "EXEMPLO DE ETIQUETA LONGA", "OUTRA ETIQUETA DE TESTE", "MMMMMMMM WWWWWWWW"):
    f, linhas = layout.fonte_etiqueta(txt)
    texto_px = (ImageFont.truetype(str(AQUI / "fontes" / "ArchivoBlack-Regular.ttf"), f).getlength(txt) if ImageFont
                else layout._larg_txt(txt, f))
    larg = texto_px + .02 * f * len(txt) + 80
    confere(linhas == 1 and larg <= 1000, f"etiqueta '{txt}': letra {f}, {larg:.0f} px em uma linha")

# 4d) legenda gravada x logotipo parado sobre fundo que se mexe
ttf = str(AQUI / "fontes" / "ArchivoBlack-Regular.ttf").replace("\\", "/").replace(":", "\\:")
falas = ["PRIMEIRA FALA AQUI", "OUTRA FRASE DIFERENTE", "MAIS UM TEXTO", "FIM DO EXEMPLO"]


def video_texto(nome, legenda, cor, extra, logo=True):
    f = [f"drawtext=fontfile='{ttf}':text='MARCA FIXA':fontsize=34:fontcolor=white:x=(w-text_w)/2:y=850"] if logo else []
    for i, tx in enumerate(falas if legenda else []):
        f.append(f"drawtext=fontfile='{ttf}':text='{tx}':fontsize=30:fontcolor={cor}:{extra}:x=(w-text_w)/2:y=500:enable='between(t,{i * 3},{i * 3 + 2.9})'")
    arq = os.path.join(tmp, nome)
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "color=c=0x406040:s=576x1024:d=12:r=10", "-vf",
                    ",".join(["hue=H=t:b='sin(t)'"] + f), "-pix_fmt", "yuv420p", arq], check=True)
    return (worker.legenda_queimada(arq, 576, 1024, 12) or {}).get("faixa")


for cor, extra, nome in (("yellow", "borderw=3:bordercolor=black", "amarela"), ("white", "borderw=3:bordercolor=black", "branca"),
                         ("black", "box=1:boxcolor=white:boxborderw=12", "escura em caixa branca")):
    fx = video_texto("leg-teste.mp4", True, cor, extra)
    confere(fx and .44 < fx[0] < .50 and .50 < fx[1] < .56, f"legenda {nome} achada no lugar certo, com logotipo na tela: {fx}")
confere(video_texto("logo-teste.mp4", False, "", "") is None, "logotipo parado não é legenda")
# quadro de 60% com legenda gravada no meio da tela: termina acima dela, sem distorcer e com a pessoa no centro
cw, ch, x, y, com = worker.recorte_pessoa({"tipo": "inteiro"}, 576, 1024, 1080, 1152, cy=.25, faixa=[.46, .54],
                                          rosto=(.05, .42), cx_rosto=.6)
confere(not com and y + ch <= .46 * 1024 and y + ch >= .42 * 1024 and x + cw <= 576 and abs(x + cw / 2 - .6 * 576) < 60,
        f"legenda gravada no meio: quadro {cw}x{ch} em x {x}, sem a legenda")

# 5) OCR do número na legenda gravada
if shutil.which("tesseract"):
    leg = os.path.join(tmp, "leg.mp4")
    fonte_ttf = str(AQUI / "fontes" / "ArchivoBlack-Regular.ttf").replace(":", "\\:")
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "color=c=0x406040:s=576x1024:d=4:r=30", "-vf",
                    f"drawtext=fontfile='{fonte_ttf}':text='BALDE DE 5 LITROS':fontsize=40:fontcolor=white:"
                    "borderw=4:bordercolor=black:x=(w-text_w)/2:y=720", "-pix_fmt", "yuv420p", leg], check=True)
    nums = worker.numeros_legenda(leg, 576, 1024, 0, 4)
    confere(any(n["valor"] == 5 and n["unidade"].startswith("litro") for n in nums or []),
            f"OCR achou o 5 LITROS da legenda gravada ({len(nums or [])} leitura(s))")
    # caso difícil: fundo colorido mexendo, letra amarela com contorno sobre coluna amarela, frases trocando a cada
    # 1,5 s e um selo parado com número no alto (não pode virar leitura)
    dif = os.path.join(tmp, "dificil.mp4")
    frases = ["E AI PESSOAL", "HOJE EU FUI", "PEGUEI UM BALDE", "BALDE DE 5 LITROS", "E NENHUM SAIU", "SABE POR QUE"]
    dts = "".join(f",drawtext=fontfile='{fonte_ttf}':text='{f}':fontsize=38:fontcolor=0xffe14d:borderw=5:bordercolor=black:"
                  f"x=(w-text_w)/2:y=650:enable='between(t,{k * 1.5},{k * 1.5 + 1.5})'" for k, f in enumerate(frases))
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=576x1024:r=30:d=9", "-vf",
                    f"hue=s=0.6,drawtext=fontfile='{fonte_ttf}':text='CANAL 24':fontsize=28:fontcolor=white:x=20:y=40{dts}",
                    "-pix_fmt", "yuv420p", dif], check=True)
    nums = worker.numeros_legenda(dif, 576, 1024, 0, 9) or []
    confere(any(n["valor"] == 5 and n["unidade"].startswith("litro") for n in nums) and not any(n["valor"] == 24 for n in nums),
            f"OCR no caso difícil: 5 LITROS lido, selo parado ignorado ({len(nums)} leitura(s))")
else:
    print("pula OCR: sem tesseract")

# C6: corte refeito ("Corrigir fala") ganha o sufixo do próprio job; o corte normal continua corte-NN
jid = "1234abcd-0000-4000-8000-000000000000"
confere(worker.nome_do_corte({"id": jid, "entrada": {"ordem": 3}}) == "corte-03", "nome do corte normal: corte-03")
confere(worker.nome_do_corte({"id": jid, "entrada": {"ordem": 3, "fala_corrigida": True}}) == "corte-03-1234abcd",
        "nome do corte refeito: corte-03-1234abcd")

print("\n" + ("TUDO OK" if not falhas else f"{len(falhas)} FALHA(S)"))
sys.exit(1 if falhas else 0)
