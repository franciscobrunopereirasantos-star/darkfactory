# Testes rápidos do worker do Animar história, sem rede e sem transcrição: trecho, texto para a IA e recusas.
# Uso: python animar_historia/teste_qualidade.py
import os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import worker as w

erros = []


def ok(cond, msg):
    if not cond:
        erros.append(msg)


def recusa(e, dur):
    try:
        w.ler_trecho(e, dur)
    except w.Recusado:
        return True
    return False


ok(w.ler_trecho({"trecho_ini_s": 10, "trecho_fim_s": 70}, 120) == (10, 70), "trecho normal")
ok(w.ler_trecho({}, 95.5) == (0, 95.5), "sem trecho = vídeo inteiro")
ok(w.ler_trecho({"trecho_ini_s": 0, "trecho_fim_s": 120.3}, 120) == (0, 120), "fim até 0,5 s além é preso na duração")
ok(recusa({"trecho_ini_s": 0, "trecho_fim_s": 200}, 120), "fim depois do vídeo é recusado")
ok(recusa({"trecho_ini_s": -1, "trecho_fim_s": 20}, 120), "início negativo é recusado")
ok(recusa({"trecho_ini_s": 50, "trecho_fim_s": 50.5}, 120), "trecho de menos de 1 s é recusado")
ok(recusa({"trecho_ini_s": "x", "trecho_fim_s": 20}, 120), "trecho que não é número é recusado")

pal = [["Era", 0.0, .3], ["uma", .3, .5], ["vez", .5, .9], ["um", .9, 1.1], ["menino.", 1.1, 1.6], ["Ele", 1.7, 1.9],
       ["correu.", 3.0, 3.5]]
txt = w.texto_para_ia(pal)
linhas = txt.strip().split("\n")
ok(linhas[0].startswith("[00:00.0–"), "linha começa no tempo da 1ª palavra")
ok(len(linhas) == 2, f"pausa longa quebra a linha (veio {len(linhas)})")
ok(txt.endswith("\n"), "texto termina com quebra de linha")

ok(w.TIPOS == ["historia_transcrever", "historia_montar"], "o worker pede transcrever e montar")

# ---- montagem (H4): só funções puras, sem ffmpeg
import montar as m
ok(m.num_js(3.0) == "3" and m.num_js(0.72) == "0.72" and m.num_js(44.13) == "44.13", "número como o JavaScript escreve")
sb = {"corte_fim_audio_s": 10, "cenas": [{"id": "c01", "ini": 0.2, "fim": 4}, {"id": "c02", "ini": 4.5, "fim": 8},
      {"id": "c03", "ini": 8, "fim": 9.5}, {"id": "fim", "ini": 10, "fim": 13}]}
cenas, FIM, TOT = m.plano(sb, True)
ok([c["id"] for c in cenas] == ["c01", "c02", "c03"], "cena depois do fim do áudio fica de fora")
ok(cenas[0]["ini"] == 0 and cenas[0]["fim"] == 4.5 and cenas[-1]["fim"] == 10, "cenas coladas, do zero ao fim do áudio")
ok(TOT == 13 and m.plano(sb, False)[2] == 10, "cartão final de 3 s só com crédito")
try:
    m.plano({"corte_fim_audio_s": 5, "cenas": [{"id": "x", "ini": 6, "fim": 8}]}, True)
    ok(False, "história sem cena no áudio é recusada")
except m.Invalido:
    pass
ass, n = m.legenda(cenas, [["vaca", 3.0, 3.3], ["voou.", 3.4, 3.8]], {"vaca@3": "VACA!"}, "@fonte", FIM)
ok("VACA!" in ass and "@fonte" in ass and n == 3, "correção palavra@ini aplicada e crédito na legenda")
ok(m.ass_texto("a{b}c\\d") == "a(b)cd", "texto sem comandos de legenda")
ok(w.destino_do_arquivo("/t", "boca:c01").endswith("c01_b.png") and w.destino_do_arquivo("/t", "narrador:feliz").endswith("feliz.png"), "nomes dos arquivos da montagem")
for ruim in ["../x", "cena:../../etc", "narrador:outro", "cena:"]:
    try:
        w.destino_do_arquivo("/t", ruim)
        ok(False, f"nome de arquivo recusado: {ruim}")
    except w.Recusado:
        pass
ok(w.ROTA == "/api/public/fabrica/animar-historia/worker/", "rota própria do Animar história")

if erros:
    print("FALHOU:", *erros, sep="\n - ")
    sys.exit(1)
print("TUDO OK")
