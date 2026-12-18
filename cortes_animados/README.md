# Cortes animados — worker de CPU (fase C2)

Prepara o vídeo enviado em `/fabrica/cortes-animados` para a escolha dos cortes. **Não corta nem anima** (C3/C4).

Contrato igual ao do Vídeo animado (`video_animado/worker.py`), na rota `/api/public/fabrica/cortes-animados/worker/`:

- `pegar` `{tipos}` → `{job}` com `entrada.video_url` (URL assinada do original).
- `upload-url` `{job_id, nome}` → `{upload_url, path}` para `cortes-animados/<pedido>/prep/<nome>`.
- `progresso` `{job_id}` → `{ok}`: sinal de vida a cada 3 min durante o job (a fábrica devolve à fila o job sem notícia há 10 min).
- `concluir` `{job_id, status, resultado | erro, definitivo?, custo_usd: 0}`. `definitivo: true` = não tentar de novo (vídeo acima de 60 min, sem fala, sem vídeo).

Jobs:

| tipo | faz | resultado |
|---|---|---|
| `cortes_preparar` | duração real (recusa > 60 min ou < 20 s), trocas de câmera (`scdet`), rostos (YuNet, 2 quadros/s), selos fixos da fonte (QR/logo) | `duracao_s`, `largura`, `altura`, `selos`, `avisos`, `preparar_path` (cenas+rostos+selos), `selos_path` (máscara) |
| `transcricao_palavras` | transcrição palavra a palavra (parakeet int8, CPU) com início e fim | `palavras_path` (`[[palavra, ini, fim]]`), `transcricao_path`, `transcricao_texto` (linhas `[mm:ss.s–mm:ss.s] fala` para a IA) |

`regras-cortes.md` é o texto que o app manda ao Gemini para escolher os cortes; `correcoes.json` são as correções de termos que valem para todo vídeo.

Teste sem a fábrica: Actions → "Cortes animados" → Run workflow com `teste_video_url` (vídeo público curto).

Modelo de rosto: `modelos/face_detection_yunet_2023mar.onnx` (OpenCV Zoo, licença MIT).


## C4 — corte animado (Papel recortado)

Job `cortes_montar_animado`: recebe o roteiro de cenas aprovado (formato de `regras-roteiro.md`: `modos`, `correcoes`,
`destaques`, `cenas`) e monta o corte animado com `animar/montar.py` + `animar/kit.py` (ícones e bonecos em SVG),
a pessoa recortada embaixo (ou num quadro) e a legenda palavra a palavra. O render é do HyperFrames
(`npx hyperframes@0.10.23 render`, Chrome sem tela). Entrada: `ordem`, `roteiro`, `ini_real`, `fim_real`,
`video_url`, `preparar_url`, `selos_url`, `palavras_corte_url`. Sobe `corte-NN-animado.mp4` e `.jpg`.
O roteiro é escrito pela IA de texto no app; o robô só confere (ícones, tempos, modos) e monta.

Também na C4: o fim do corte para na última palavra que termina até o ponto pedido (+0,25 s), e o
`cortes_preparar` avisa quando o vídeo já tem legenda gravada (`legenda_queimada`); com `sem_legenda: true`
no `cortes_cortar`, o corte sai sem a nossa legenda.

### Qualidade do animado (18/12)
- Fonte em pé: o vídeo da pessoa corta a altura (proporção certa, sem achatar) e fica na parte de cima, onde está
  o rosto; a legenda já gravada, mais abaixo, sai do quadro. Fonte deitada com legenda embaixo: o quadro fecha
  acima da legenda. Se a legenda gravada ainda aparecer num modo, a nossa sai nesse modo (`sem_legenda_modos`).
- `animar/layout.py`: antes de montar, confere por código a caixa de cada elemento (ícone, boneco com rótulo,
  número, carimbo girado, etiqueta). Nada cobre rótulo, cabeça ou número; nada fica dentro do vídeo no modo
  `pessoa`. Move o mínimo, depois diminui; se não couber, tira o menos importante. Volta em `ajustes_layout`.
- Número com sufixo sai com espaço ("5 LITROS"). Ícones novos: `caranguejo`, `balde`.
- `cortes_cortar` lê com OCR (tesseract) os números da legenda gravada no trecho e devolve `legenda_numeros`
  (só número e unidade), para o app conferir o número falado antes do roteiro.
- Testes sem fábrica: `python cortes_animados/teste_qualidade.py` (dados sintéticos).
