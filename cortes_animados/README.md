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
