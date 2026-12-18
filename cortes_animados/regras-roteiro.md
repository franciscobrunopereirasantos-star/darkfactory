# Regras do roteiro de cenas — estilo Papel recortado

Entrada: transcrição com tempo por palavra (`[palavra, início, fim]`).
Saída: JSON com `duracao`, `correcoes`, `destaques` e `cenas`. O `montar.py` lê esse JSON.

## Cenas
- Uma cena por ideia. A troca de cena vem no início de uma frase, a cada 3 a 7 s.
- Cada cena tem de 1 a 4 elementos. Nunca encher o papel.
- Cada elemento entra (`entra`) no início da palavra que ele ilustra, nunca antes.
- Etiqueta (`etiqueta`) = o assunto da cena em até 4 palavras, tirado da própria fala. Vermelha para escândalo ou problema, preta para o resto. `sub` explica o termo técnico ("SISTEMA NOVO DO GOVERNO").
- Número falado vira `numero` gigante (contador) ou `barra` (porcentagem).
- Frase de efeito vira `carimbo`, no máximo 1 a cada 15 s.
- Coisa abstrata vira objeto: governo/república/STF = `predio` com rótulo; povo = `pessoas`; sistema = `engrenagem`; Pix/transferência = `celular`; imposto/nota = `nota`; dinheiro = `cedula`/`moeda`; risco = `alerta`; investigar = `lupa`; prazo = `calendario`/`relogio`.
- O objeto principal da história tem que aparecer (história de caranguejo = `caranguejo` e `balde`). `pessoas` é só para gente: nunca usar no lugar de bicho ou coisa. Se não existir ícone para o objeto, usar etiqueta ou número, não um ícone sem relação.
- Carimbo e número não cobrem rótulo nem cabeça de boneco. No modo `pessoa`, nenhum elemento em cima do rosto.
- Pessoa citada ("você", "o cara", "a diarista") = `boneco` com o humor da fala. O mesmo personagem mantém a mesma roupa no vídeo inteiro. A cor de `estilo.roupa` é sempre em hex (ex.: `#d6262b`), nunca o nome da cor.

## Área e tamanhos (tela 1080×1920)
- O papel vai de y=0 a y≈1040. A etiqueta ocupa y 310–420. Os elementos ficam em y 470–880 e x 150–880 (à direita de 880 fica a barra de botões do TikTok).
- Ícone principal: 300–440 px. Secundários: 140–240 px. Boneco: 160–300 px.

## Legenda
- `correcoes` arruma o que a transcrição errou (["sua negação", "sonegação"]). Nunca muda o sentido.
- Palavrão é censurado com asterisco no meio (M*RDA).
- `destaques` = 1 palavra-chave por frase: número, nome do sistema ou a palavra que carrega a ideia.

## Vindo de um corte (`animar.py`)
- `python animar.py preparar <pasta> <id>` cria `cortes/animado-NN/` com `pedido.json` (título, duração, ideias do
  corte já em segundos do corte, planos de câmera) e `palavras.json` (já corrigidas). Escreva `roteiro.json` ali
  só com `modos`, `correcoes`, `destaques` e `cenas`; áudio, vídeos da pessoa e duração o script completa.
- Padrão de modos: abre em `animacao` (tela cheia) por 3–8 s, segue `dividida`, usa `pessoa` (quadro) num momento
  de fala forte sem objeto para desenhar, e pode fechar em `animacao` na virada final.
- Número com prefixo/sufixo longo ("US$ 25 MI"): `"tam": 160` no `numero` para não encostar nas bordas.
  Valor alto vira unidade ("15" + " MIL"), nunca "15.000" (quebra linha).
- Rótulos usam as palavras da fala ("OUTRAS PESSOAS"), não interpretação ("INVESTIDORES").
- Depois: `python animar.py montar <pasta> <id>` (check + render → `cortes/corte-NN-animado.mp4` e página atualizada).
