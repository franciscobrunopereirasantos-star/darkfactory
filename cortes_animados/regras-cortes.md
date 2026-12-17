# Regras para a IA escolher os cortes

Entrada: `transcricao.txt` gerado por `cortar.py preparar` (linhas `[mm:ss.s–mm:ss.s] fala`).
Saída: `cortes.json` na mesma pasta. Depois roda `cortar.py cortar <pasta>`.

## O que é um bom corte

Um trecho de **25 a 75 s** (ideal 30–60 s) que se sustenta **sem o resto do vídeo**:

1. **Começa numa ideia completa.** A primeira frase não pode depender do minuto anterior
   ("e aí ele falou isso", "como eu disse"). Se depender, avance o início ou descarte.
2. **Tem virada.** Uma afirmação e depois algo que complica, prova ou surpreende: um número,
   uma história com desfecho, uma opinião forte, uma comparação, um erro confessado.
3. **Termina numa frase fechada**, não num "então…" que continua. O fim é o fim de uma frase.
4. **Fala de uma coisa só.** Se mudou de assunto no meio, corte antes.

Descarte: vinheta, propaganda/patrocínio, leitura de chat, "manda like", silêncio,
problemas técnicos, conversa interna ("tá me ouvindo?").

## Quantos

- Vídeo até 20 min: 3 a 5 cortes. Até 1 h: 5 a 8. Live longa: até 12.
- Cortes não se sobrepõem. Prefira menos e bons a muitos e fracos.
- Ordene por `nota` (0–10): força do gancho dos primeiros 3 s + virada + fecho.

## Campos de cada corte

```json
{
  "id": 1,
  "ini": 754.2,
  "fim": 801.9,
  "titulo": "Por que a Disney quase faliu",
  "texto_tela": "A DISNEY QUASE QUEBROU",
  "nota": 8.5,
  "por_que": "abre com número chocante, conta a virada e fecha com a lição",
  "animacao": {
    "vale_animar": true,
    "estilo": "papel-recortado",
    "ideias": [
      {"t": 760.1, "o_que": "contador de dívida subindo até US$ 1 bi"},
      {"t": 778.4, "o_que": "castelo + carimbo FALIU riscado"}
    ]
  }
}
```

- `ini`/`fim` em segundos do vídeo original. O script ajusta para o começo/fim exato das palavras.
- `titulo`: até 50 caracteres, promessa do corte, sem caça-clique falso.
- `texto_tela`: até 6 palavras, aparece em cima nos primeiros 2,5 s. Palavras diferentes da fala.
- `animacao.vale_animar`: true quando o trecho tem números, listas, comparações, lugares,
  empresas, dinheiro, tempo — coisas que um desenho explica. Conversa abstrata/emocional: false.
- `animacao.ideias`: 2 a 5 momentos com o tempo (original) e o que desenhar. Serve de base para
  `regras-roteiro.md` quando a pessoa clicar em **Animar**.

## Correções de termos (`correcoes.json`)

A transcrição erra nomes e termos técnicos em inglês (ex.: "cups" → cookies, "Info Stiller" → infostealer,
"Clode" → Claude). Ao ler a transcrição, anote os erros e escreva `<pasta>/correcoes.json`:

```json
{"cups": "cookies", "cloud tim work": "Claude Cowork", "o cloud virou": "o Claude virou"}
```

- Chave = o que saiu errado (uma ou mais palavras, maiúsculas e pontuação não importam); valor = o certo.
- Só troque o que o contexto confirma. Palavra que às vezes está certa ("cloud" = nuvem) entra com as
  palavras vizinhas ("o cloud virou"), não sozinha.
- Termo que erra em qualquer vídeo vai para `ferramentas/correcoes.json` (vale para todos).
- O `cortar` aplica as duas listas na legenda e no `-palavras.json` do Animar.

## Selos da fonte

O `preparar` acha sozinho sobreposições fixas do vídeo original (QR de patrocínio, logo do canal) e o `cortar`
apaga a caixa (delogo, preenche com o cenário em volta) enquanto ela está na tela. Não é preciso fazer nada; confira `selos.png` se algo sumir que não devia.

## Proibido

- Inventar fala que não está na transcrição. Título e texto de tela resumem o que foi dito.
- Cortar no meio de uma palavra ou frase.
