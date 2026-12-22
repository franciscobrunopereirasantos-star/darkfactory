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

ok(w.TIPOS == ["historia_transcrever"], "o worker só pede historia_transcrever")
ok(w.ROTA == "/api/public/fabrica/animar-historia/worker/", "rota própria do Animar história")

if erros:
    print("FALHOU:", *erros, sep="\n - ")
    sys.exit(1)
print("TUDO OK")
