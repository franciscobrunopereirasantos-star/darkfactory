// Helpers exclusivos da montagem historia_ilustrada. Sem GPU, TTS ou serviços pagos.
import fs from "node:fs";
import path from "node:path";
import { ffmpeg } from "./util.mjs";

export function linhasCartela(texto, max) {
  // Quebras reais e \n literal são intencionais; NBSP une palavras em vez de ser apagado.
  const paragrafos = String(texto).replace(/\\n/g, "\n").replace(/\r\n?/g, "\n").split("\n");
  return paragrafos.flatMap(paragrafo => {
    const palavras = paragrafo.replace(/^[ \t ]+|[ \t ]+$/g, "").split(/[ \t]+/).filter(Boolean);
    if (!palavras.length) return [""];
    const linhas = [];
    let atual = "";
    for (const palavra of palavras) {
      if (atual && Array.from(`${atual} ${palavra}`).length > max) { linhas.push(atual); atual = palavra; }
      else atual = atual ? `${atual} ${palavra}` : palavra;
    }
    linhas.push(atual);
    return linhas;
  });
}

export async function renderizarCartela(texto, duracao, pasta, nome, { W, H, FPS, FONTE, FADE }) {
  const vert = H > W;
  const linhas = linhasCartela(texto, vert ? 16 : 30);
  // Um drawtext por linha: LF nunca chega ao rasterizador como glifo ausente (U+0020/tofu).
  const maior = Math.max(1, ...linhas.map(l => Array.from(l).length));
  const fonte = Math.max(12, Math.floor(Math.min(vert ? 84 : 60, W * 0.85 / (maior * 0.75), H * 0.75 / (linhas.length * 1.25))));
  const passo = fonte + 16;
  const inicio = (H - linhas.length * passo) / 2;
  const draws = linhas.flatMap((linha, i) => {
    if (!linha) return [];
    const txt = path.join(pasta, `${nome}-linha-${i}.txt`);
    fs.writeFileSync(txt, linha);
    return [`drawtext=fontfile=${FONTE}:textfile=${txt}:expansion=none:fontcolor=white:fontsize=${fonte}:x=(w-text_w)/2:y=${Math.round(inicio + i * passo)}`];
  });
  const faixa = vert ? ["drawbox=x=0:y=ih*0.3:w=iw:h=ih*0.4:color=0x7c3aed@0.22:t=fill"] : [];
  const filtros = [...faixa, ...draws, `fade=t=in:st=0:d=${FADE}`, `fade=t=out:st=${Math.max(0, duracao - FADE).toFixed(3)}:d=${FADE}`, "format=yuv420p"];
  const saida = path.join(pasta, `${nome}.mp4`);
  await ffmpeg(["-f", "lavfi", "-i", `color=c=0x0f0f14:s=${W}x${H}:r=${FPS}:d=${duracao.toFixed(3)}`,
    "-vf", filtros.join(","), "-an", "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-r", String(FPS), saida]);
  return saida;
}

export async function renderizarImagem(arquivo, duracao, pasta, nome, kenBurns, { W, H, FPS, FADE }) {
  const frames = Math.max(1, Math.ceil(duracao * FPS));
  const base = `scale=${W * 2}:${H * 2}:force_original_aspect_ratio=increase,crop=${W * 2}:${H * 2}`;
  const movimento = kenBurns !== false
    ? `zoompan=z='1+0.03*min(on/${Math.max(1, frames - 1)},1)':x='iw/2-iw/zoom/2':y='ih/2-ih/zoom/2':d=1:s=${W}x${H}:fps=${FPS}`
    : `scale=${W}:${H},fps=${FPS}`;
  const saida = path.join(pasta, `${nome}.mp4`);
  await ffmpeg(["-loop", "1", "-framerate", String(FPS), "-i", arquivo, "-t", duracao.toFixed(3),
    "-vf", `${base},${movimento},setsar=1,fade=t=in:st=0:d=${FADE},fade=t=out:st=${Math.max(0, duracao - FADE).toFixed(3)}:d=${FADE},format=yuv420p`,
    "-an", "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-r", String(FPS), saida]);
  return saida;
}
