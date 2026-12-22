# Animar história — worker de CPU

Fase H2: quando a pessoa clica em "Começar" num pedido do Animar história, a fábrica cria um job
`historia_transcrever` e acorda este worker (`repository_dispatch` do tipo `animar-historia`).

O worker:
1. baixa o vídeo enviado (URL assinada, válida por 2 h) e mede a duração do arquivo inteiro;
2. confere o trecho escolhido (`trecho_ini_s`, `trecho_fim_s`); trecho fora do vídeo, sem áudio ou sem fala é
   falha definitiva, com mensagem legível;
3. corta o trecho (`trecho.mp4`, áudio original), tira `audio.wav` (16 kHz mono) e transcreve palavra a palavra
   com o parakeet local (CPU, sem custo);
4. sobe `trecho.mp4`, `audio.wav`, `palavras.json` ([[palavra, início, fim]...], contando do início do trecho)
   e `transcricao.txt` (linhas `[mm:ss.s–mm:ss.s] fala`) em `animar-historia/<pedido>/prep/`;
5. devolve `duracao_s`, `trecho_s`, `palavras`, os caminhos e `transcricao_texto`.

A história em cenas (IA de texto), a aprovação e o custo ficam no app. Aqui não há imagem, voz, GPU nem publicação.

Teste local, sem a fábrica:

```
python animar_historia/teste_qualidade.py
AH_SIMULADO=<pasta> python animar_historia/worker.py   # jobs em <pasta>/jobs/*.json, saídas em <pasta>/saida
```

Repositório público: nenhuma fala, crédito, custo ou chave em arquivo ou log. Logs só com id, contagem e tempo.
