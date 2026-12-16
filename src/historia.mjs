// Formato historia_ilustrada: cenas com clipe LTX (imagem como 1º quadro) ou cartela, falas por personagem,
// música com ducking, legenda queimada, vídeo 16:9 + short 9:16.
// Fase 1 (sem GPU): prepararHistoria gera as vozes e calcula a duração de cada clipe.
// Fase 2 (GPU, no pod): os clipes são gerados pelo ltx/lote_gpu.py.
// Fase 3 (sem GPU): montarHistoria junta tudo, confere e entrega.
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { ffmpeg, duracao, baixar, log } from "./util.mjs";
import { vozElevenLabs } from "./voz.mjs";
import { conferir } from "./conferencia.mjs";
import { progresso, enviarArquivo } from "./api.mjs";
import { srtDaTimeline, medirFalasNativas } from "./historia-legendas.mjs";
import { linhasCartela, renderizarCartela, renderizarImagem } from "./cenas-estaticas.mjs";

const FONTES = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "../fonts");
const FONTE = path.join(FONTES, "Inter-Bold.otf");
// Tamanho do vídeo principal: 16:9 (1280x720) por padrão; pedidos com aspecto 9:16 saem verticais (1080x1920).
let W = 1280, H = 720;
const FPS = 24;
const ENTRADA = 0.3; // respiro antes da 1ª fala da cena
const ENTRE_FALAS = 0.25;
const FADE = 0.15; // 0,15 s de saída + 0,15 s de entrada = 0,3 s entre cenas
export const CLIPE_MIN = 5, CLIPE_MAX = 10;
const CENA_MIN = 2; // cena com fala muito curta (ex.: gancho de 1 s) ainda dura pelo menos 2 s
const CARTELA_FINAL_SHORT = "A história completa está no canal e em fuiperguntar.com.br";

const nCena = (c, i) => (/^\d+$/.test(String(c.id)) ? Number(c.id) : i + 1);
const segura = (s) => String(s).replace(/[^a-zA-Z0-9_-]/g, "_");

function quebrar(texto, max) { return linhasCartela(texto, max).join("\n"); }

/** Gera as vozes de todas as falas e devolve o plano da história (sem GPU). */
export async function prepararHistoria(pedido, pasta) {
  const e = pedido.entrada || {};
  const cenas = e.cenas || [];
  if (!cenas.length) throw new Error("historia_ilustrada sem cenas");
  let custo = 0;
  const plano = [];
  for (let i = 0; i < cenas.length; i++) {
    const c = cenas[i];
    if (c.voz_nativa && c.tipo === "clipe") {
      // Voz gerada pelo próprio LTX junto com o clipe (boca sincronizada): o áudio vem do clipe e a fala vira só legenda.
      const d = Math.min(CLIPE_MAX + 0.5, Math.max(2, Number(c.duracao_clipe_s || c.duracao_s) || 5));
      const falas = (c.falas || []).map((f) => ({ arquivo: null, nativa: true, dur: Math.max(0.5, d - 0.5), inicio: 0.25,
        texto: f.texto || "", falante: f.falante || "" }));
      plano.push({ id: String(c.id), n: nCena(c, i), tipo: "clipe", falas, durClipe: d, durCena: d, congelado: 0, voz_nativa: true,
        imagem_url: c.imagem_url, prompt: c.prompt_movimento, clipe_url: c.clipe_url, clipePronto: !!c.clipe_url,
        corte_inicio_s: Number(c.corte_inicio_s ?? 0), corte_fim_s: c.corte_fim_s === undefined ? undefined : Number(c.corte_fim_s), duracao_s: c.duracao_s === undefined ? undefined : Number(c.duracao_s) });
      continue;
    }
    const falas = [];
    for (let k = 0; k < (c.falas || []).length; k++) {
      const f = c.falas[k];
      const bruto = path.join(pasta, `fala-${segura(c.id)}-${k}.mp3`);
      if (f.audio_url) await baixar(f.audio_url, bruto);
      else if (f.voz_id && f.texto) custo += (await vozElevenLabs(f.texto, f.voz_id, bruto)).custo_usd;
      else throw new Error(`cena ${c.id}, fala ${k + 1}: precisa de voz_id + texto ou audio_url`);
      const wav = path.join(pasta, `fala-${segura(c.id)}-${k}.wav`);
      await ffmpeg(["-i", bruto, "-ar", "44100", "-ac", "2", wav]);
      falas.push({ arquivo: wav, dur: await duracao(wav), texto: f.texto || "", falante: f.falante || "" });
    }
    const audio = falas.reduce((s, f) => s + f.dur, 0) + ENTRE_FALAS * Math.max(0, falas.length - 1);
    const precisa = falas.length ? ENTRADA + audio + 0.3 : 0; // = falas + 0,6 s
    const tipo = ["cartela", "imagem"].includes(c.tipo) ? c.tipo : "clipe";
    if (tipo === "imagem" && (!c.imagem_url || !(Number(c.duracao_s) > 0))) throw new Error(`cena ${c.id}: imagem requer URL e duração`);
    const durClipe = tipo === "clipe" ? Math.min(CLIPE_MAX, Math.max(CLIPE_MIN, precisa)) : 0;
    // Cena com fala dura o tempo da fala (+ respiros), mesmo que o clipe seja mais longo: o clipe é cortado.
    // Antes a cena nunca ficava menor que o clipe (mín. 5 s) e falas curtas deixavam 1,5–3 s de silêncio.
    const durCena = tipo === "clipe" ? (falas.length ? Math.max(CENA_MIN, precisa) : durClipe) : Number(c.duracao_s) > 0 ? Number(c.duracao_s) : falas.length ? Math.max(3, precisa) : 3;
    plano.push({ id: String(c.id), n: nCena(c, i), tipo, falas, durClipe, durCena, congelado: Math.max(0, durCena - durClipe),
      imagem_url: c.imagem_url, ken_burns: c.ken_burns ?? true, prompt: c.prompt_movimento, texto_cartela: c.texto_cartela, clipe_url: c.clipe_url, clipePronto: !!c.clipe_url,
      corte_inicio_s: Number(c.corte_inicio_s ?? 0), corte_fim_s: c.corte_fim_s === undefined ? undefined : Number(c.corte_fim_s), duracao_s: c.duracao_s === undefined ? undefined : Number(c.duracao_s) });
  }
  return { plano, custo_voz: custo };
}

/** Lista de clipes que a GPU precisa gerar para este pedido. */
export const trabalhosGpu = (pedido, plano) =>
  plano.filter((c) => c.tipo === "clipe" && !c.clipePronto).map((c) => ({
    pedido_id: pedido.id, cena: c.id, seed: 1000 + c.n, imagem_url: c.imagem_url, prompt: c.prompt, dur: Number(c.durClipe.toFixed(3)),
    nome: `clipes/cena-${segura(c.id)}.mp4`,
  }));

async function segmentoCartela(texto, d, pasta, nome) {
  return renderizarCartela(texto, d, pasta, nome, { W, H, FPS, FONTE, FADE });
}

/** Trecho realmente utilizado; nunca estende o clipe. em_s das falas/efeitos passa a contar deste início. */
export function calcularCorteClipe(real, c = {}) {
  if (!Number.isFinite(real) || real <= 0) throw new Error("duração real do clipe inválida");
  const inicio = Number(c.corte_inicio_s ?? 0);
  const fimInformado = c.corte_fim_s === undefined ? undefined : Number(c.corte_fim_s);
  const durInformada = c.duracao_s === undefined ? undefined : Number(c.duracao_s);
  if (!Number.isFinite(inicio) || inicio < 0) throw new Error("corte_inicio_s inválido");
  if (inicio >= real) throw new Error(`corte_inicio_s ${inicio} está além do fim do clipe (${real} s)`);
  if (fimInformado !== undefined && (!Number.isFinite(fimInformado) || fimInformado <= inicio)) throw new Error("corte_fim_s deve ser maior que corte_inicio_s");
  if (durInformada !== undefined && (!Number.isFinite(durInformada) || durInformada <= 0)) throw new Error("duracao_s deve ser positiva");
  const fimPedido = fimInformado ?? (durInformada === undefined ? undefined : inicio + durInformada);
  const fim = fimInformado !== undefined ? Math.min(real, fimInformado)
    : durInformada !== undefined && durInformada < real ? Math.min(real, inicio + durInformada) : real;
  if (!(fim > inicio)) throw new Error("corte resultou em trecho vazio");
  return { inicio, fim, duracao: fim - inicio,
    aviso: fimPedido !== undefined && fimPedido > real + 0.001 ? `trecho pedido até ${fimPedido.toFixed(3)} s; clipe termina em ${real.toFixed(3)} s, sem alongamento` : null };
}

/** Clipe com voz nativa: corte seco (sem escurecer), para a fala que começa no 1º quadro ou termina no último não cair no escuro (F33, 16/12). Demais clipes mantêm o fade de 0,15 s. */
export function fadeClipe(c) {
  if (c.voz_nativa) return "";
  return `fade=t=in:st=0:d=${FADE},fade=t=out:st=${(c.durCena - FADE).toFixed(3)}:d=${FADE},`;
}

// Clipe LTX + congelamento do último quadro com zoom lento quando a fala passa de 10 s.
async function segmentoClipe(clipe, c, pasta, nome) {
  const saida = path.join(pasta, `${nome}.mp4`);
  const base = `scale=${W}:${H}:force_original_aspect_ratio=increase,crop=${W}:${H},fps=${FPS},setsar=1`;
  const busca = [];
  if (c.congelado > 0.05) {
    const quadro = path.join(pasta, `${nome}-ultimo.png`);
    await ffmpeg(["-sseof", "-0.1", "-i", clipe, "-frames:v", "1", "-update", "1", quadro]);
    const n = Math.ceil(c.congelado * FPS);
    const W2 = W * 2, H2 = H * 2;
    const cong = path.join(pasta, `${nome}-cong.mp4`);
    await ffmpeg([
      "-loop", "1", "-i", quadro, "-t", c.congelado.toFixed(3),
      "-vf", `scale=${W2}:${H2},zoompan=z='1+0.06*on/${n}':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':d=1:s=${W}x${H}:fps=${FPS},setsar=1,format=yuv420p`,
      "-an", "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", cong,
    ]);
    const lista = path.join(pasta, `${nome}-lista.txt`);
    const parte1 = path.join(pasta, `${nome}-p1.mp4`);
    await ffmpeg([...busca, "-i", clipe, "-t", c.durClipe.toFixed(3), "-vf", `${base},format=yuv420p`, "-an", "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", parte1]);
    fs.writeFileSync(lista, `file '${parte1}'\nfile '${cong}'\n`);
    const junto = path.join(pasta, `${nome}-junto.mp4`);
    await ffmpeg(["-f", "concat", "-safe", "0", "-i", lista, "-c", "copy", junto]);
    clipe = junto;
  }
  const limita = c.corteAplicado
    ? `trim=start=${c.corte_inicio_s.toFixed(3)}:end=${c.corte_fim_s.toFixed(3)},setpts=PTS-STARTPTS,`
    : `tpad=stop_mode=clone:stop_duration=1,trim=duration=${c.durCena.toFixed(3)},`;
  await ffmpeg([
    ...busca, "-i", clipe, "-t", c.durCena.toFixed(3),
    "-vf", `${c.corteAplicado ? limita + base + "," : base + "," + limita}` +
      `${fadeClipe(c)}format=yuv420p`,
    "-an", "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-r", String(FPS), saida,
  ]);
  return saida;
}

// Áudio da cena: 0,3 s de respiro, falas em sequência com 0,25 s entre elas, silêncio até o fim da cena.
async function audioCena(c, pasta, nome) {
  const saida = path.join(pasta, `${nome}.wav`);
  if (c.voz_nativa && c.arquivoClipe) {
    try {
      const limiteAudio = c.corteAplicado ? `atrim=start=${c.corte_inicio_s.toFixed(3)}:end=${c.corte_fim_s.toFixed(3)},` : "";
      await ffmpeg(["-i", c.arquivoClipe, "-vn", "-af", `${limiteAudio}asetpts=PTS-STARTPTS,aresample=44100,apad`, "-t", c.durCena.toFixed(3), "-ar", "44100", "-ac", "2", saida],
        { timeoutMin: 3 });
      return saida;
    } catch (e) {
      log(`cena ${c.id}: clipe sem áudio da voz nativa (${String(e.message).slice(0, 120)}); usando silêncio`);
    }
    await ffmpeg(["-f", "lavfi", "-i", "anullsrc=r=44100:cl=stereo", "-t", c.durCena.toFixed(3), saida], { timeoutMin: 3 });
    return saida;
  }
  if (!c.falas.length) {
    await ffmpeg(["-f", "lavfi", "-i", "anullsrc=r=44100:cl=stereo", "-t", c.durCena.toFixed(3), saida], { timeoutMin: 3 });
    return saida;
  }
  const args = [], partes = [];
  let t = ENTRADA;
  c.falas.forEach((f, k) => {
    args.push("-i", f.arquivo);
    const ms = Math.round(t * 1000);
    partes.push(`[${k}:a]adelay=${ms}|${ms}[a${k}]`);
    f.inicio = t;
    t += f.dur + ENTRE_FALAS;
  });
  const mix = c.falas.map((_, k) => `[a${k}]`).join("");
  // Corte pelo -t de saída (e não por atrim depois do apad): com apad infinito o atrim às vezes não
  // encerra o grafo e o ffmpeg fica rodando sem fim (F19, História Netflix cena 31).
  await ffmpeg([...args, "-filter_complex",
    `${partes.join(";")};${mix}amix=inputs=${c.falas.length}:duration=longest:normalize=0,apad[s]`,
    "-map", "[s]", "-t", c.durCena.toFixed(3), "-ar", "44100", "-ac", "2", saida], { timeoutMin: 3 });
  return saida;
}

const ts = (s) => {
  const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60), x = (s % 60).toFixed(2).padStart(5, "0");
  return `${h}:${String(m).padStart(2, "0")}:${x}`;
};
const assTexto = (t) => t.replace(/[{}\\]/g, "").replace(/\s+/g, " ").trim();

function legendasDaFala(f, inicioCena) {
  const palavras = (f.texto || "").split(/\s+/).filter(Boolean);
  const blocos = [];
  for (let k = 0; k < palavras.length; k += 6) blocos.push(palavras.slice(k, k + 6).join(" "));
  const total = blocos.reduce((s, b) => s + b.length, 0) || 1;
  let t = inicioCena + f.inicio;
  return blocos.map((b) => { const d = (f.dur * b.length) / total; const ev = [t, t + d, b]; t += d; return ev; });
}

function arquivoAss(legendas, w, h, fonte, margemV, extra = "") {
  return `[Script Info]\nScriptType: v4.00+\nPlayResX: ${w}\nPlayResY: ${h}\nWrapStyle: 0\n\n[V4+ Styles]\n` +
    "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding\n" +
    `Style: L,Inter,${fonte},&H00FFFFFF,&H00FFFFFF,&H00000000,&H80000000,-1,0,0,0,100,100,0,0,1,4,1,2,60,60,${margemV},1\n\n` +
    "[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n" +
    legendas.map(([a, b, x]) => `Dialogue: 0,${ts(a)},${ts(b)},L,,0,0,0,,${assTexto(x)}`).join("\n") + extra + "\n";
}

// Trilha mais curta que o vídeo: repete com crossfade de 2 s (sem corte seco) até cobrir a duração.
export async function trilhaComLoop(musica, d, pasta, nome) {
  const m = await duracao(musica);
  if (!(m > 0) || m >= d + 0.5) return musica;
  const XF = Math.min(2, m / 3);
  const n = Math.min(40, Math.ceil((d - XF) / (m - XF)) + 1);
  const ent = [];
  for (let i = 0; i < n; i++) ent.push("-i", musica);
  let f = "", ant = "[0:a]";
  for (let i = 1; i < n; i++) {
    const out = i === n - 1 ? "[t]" : `[x${i}]`;
    f += `${ant}[${i}:a]acrossfade=d=${XF.toFixed(2)}:c1=tri:c2=tri${out};`;
    ant = out;
  }
  const saida = path.join(pasta, `${nome}-trilha.wav`);
  await ffmpeg([...ent, "-filter_complex", f.replace(/;$/, ""), "-map", "[t]", "-ar", "44100", "-ac", "2", saida]);
  return saida;
}

// ---------- Trilha por trecho + efeitos sonoros (Luma e Malu, 18/11) ----------
// entrada.trilhas: [{ url, de: "<id cena>", ate: "<id cena>", volume_db? }] — cada trecho com a sua música,
// troca com crossfade. entrada.efeitos: [{ cena, tipo, em_s?, volume_db? }] — efeitos sintetizados aqui.
const XF_TRILHA = 1.2;
export async function montarTrilhas(trilhas, tempos, total, pasta) {
  const idx = (id) => tempos.findIndex((x) => String(x.cena) === String(id));
  const partes = [];
  for (let i = 0; i < trilhas.length; i++) {
    const tr = trilhas[i];
    const a = idx(tr.de), b = idx(tr.ate);
    if (a < 0 || b < a || !tr.url) throw new Error(`trilha ${i + 1}: intervalo ${tr.de}–${tr.ate} inválido`);
    const ini = Math.max(0, tempos[a].inicio - (i > 0 ? XF_TRILHA / 2 : 0));
    const fim = Math.min(total, tempos[b].fim + (i < trilhas.length - 1 ? XF_TRILHA / 2 : 0));
    log(`trilha ${i + 1}: ${tr.de}–${tr.ate} ${ini.toFixed(3)}–${fim.toFixed(3)} s (inclui cartelas/imagens)`);
    const bruto = path.join(pasta, `trilha-${i}`);
    await baixar(tr.url, bruto);
    const d = fim - ini;
    const loop = await trilhaComLoop(bruto, d + 0.5, pasta, `trilha-${i}`);
    const saida = path.join(pasta, `trilha-${i}.wav`);
    const fin = Math.min(d / 2, i === 0 ? 0.05 : XF_TRILHA), fout = Math.min(d / 2, i === trilhas.length - 1 ? 1.5 : XF_TRILHA);
    const ms = Math.round(ini * 1000);
    await ffmpeg(["-i", loop, "-af",
      `atrim=0:${d.toFixed(3)},asetpts=PTS-STARTPTS,aformat=channel_layouts=stereo,volume=${Number(tr.volume_db ?? 0)}dB,` +
      `afade=t=in:st=0:d=${fin},afade=t=out:st=${Math.max(0, d - fout).toFixed(3)}:d=${fout},adelay=${ms}|${ms},apad`,
      "-t", total.toFixed(3), "-ar", "44100", "-ac", "2", saida], { timeoutMin: 3 });
    partes.push(saida);
  }
  if (!partes.length) return null;
  if (partes.length === 1) return partes[0];
  const saida = path.join(pasta, "trilhas.wav");
  await ffmpeg([...partes.flatMap((x) => ["-i", x]), "-filter_complex",
    `${partes.map((_, k) => `[${k}:a]`).join("")}amix=inputs=${partes.length}:normalize=0:duration=longest[t]`,
    "-map", "[t]", "-t", total.toFixed(3), "-ar", "44100", "-ac", "2", saida], { timeoutMin: 3 });
  return saida;
}

export const SFX = {
  plim: ["0.35*(sin(2*PI*2093*t)+0.6*sin(2*PI*3136*t))*exp(-7*t)", 0.7],
  ding: ["0.4*(sin(2*PI*1318.5*t)+0.5*sin(2*PI*2637*t))*exp(-4*t)", 1.0],
  // Toque curto em bola de borracha/plástico: grave removido, "ploque" infantil sintetizado, 200 ms.
  tuc: ["0.42*sin(2*PI*(520-900*t)*t)*exp(-24*t)+0.10*sin(2*PI*1500*t)*exp(-60*t)", 0.20],
  pop: ["0.6*sin(2*PI*(350+2600*t)*t)*exp(-22*t)", 0.16],
  plunc: ["0.45*sin(2*PI*(520-380*t)*t)*exp(-2.5*t)", 0.9],
  passos: ["0.5*sin(2*PI*110*t)*(exp(-30*mod(t,0.32)))*lt(t,1.28)", 1.3],
  assinatura: ["0.35*(sin(2*PI*523.25*t)*exp(-5*t)*lt(t,0.3)+sin(2*PI*659.25*(t-0.3))*exp(-5*(t-0.3))*gte(t,0.3)*lt(t,0.6)+sin(2*PI*783.99*(t-0.6))*exp(-3*(t-0.6))*gte(t,0.6))", 1.8],
};

export const volumePadraoEfeito = (tipo) => tipo === "tuc" ? -10 : -6; // tuc: 4 dB mais leve

export async function montarEfeitos(efeitos, tempos, total, pasta) {
  const partes = [];
  for (let i = 0; i < efeitos.length; i++) {
    const ef = efeitos[i];
    const def = SFX[ef.tipo];
    const cena = tempos.find((x) => String(x.cena) === String(ef.cena));
    if (!def || !cena) { log(`efeito ${ef.tipo} na cena ${ef.cena}: não encontrado; ignorado`); continue; }
    const t0 = Math.max(0, cena.inicio + Number(ef.em_s ?? 0.1));
    const ms = Math.round(t0 * 1000);
    const saida = path.join(pasta, `sfx-${i}.wav`);
    await ffmpeg(["-f", "lavfi", "-i", `aevalsrc='${def[0]}':s=44100:d=${def[1]}`, "-af",
      `volume=${Number(ef.volume_db ?? volumePadraoEfeito(ef.tipo))}dB,aformat=channel_layouts=stereo,adelay=${ms}|${ms},apad`,
      "-t", total.toFixed(3), "-ar", "44100", "-ac", "2", saida], { timeoutMin: 2 });
    partes.push(saida);
  }
  if (!partes.length) return null;
  const saida = path.join(pasta, "efeitos.wav");
  if (partes.length === 1) { fs.copyFileSync(partes[0], saida); return saida; }
  await ffmpeg([...partes.flatMap((x) => ["-i", x]), "-filter_complex",
    `${partes.map((_, k) => `[${k}:a]`).join("")}amix=inputs=${partes.length}:normalize=0:duration=longest[e]`,
    "-map", "[e]", "-t", total.toFixed(3), "-ar", "44100", "-ac", "2", saida], { timeoutMin: 3 });
  return saida;
}

// Voz + música com ducking + loudness -14 LUFS.
async function mixarAudio(voz, musicaUrl, musicaDb, pasta, nome) {
  const saida = path.join(pasta, `${nome}-mix.wav`);
  if (!musicaUrl) {
    await ffmpeg(["-i", voz, "-af", "loudnorm=I=-14:TP=-1.5:LRA=11", "-ar", "44100", "-ac", "2", saida]);
    return saida;
  }
  const local = !/^https?:/i.test(musicaUrl) && fs.existsSync(musicaUrl);
  const musica = local ? musicaUrl : path.join(pasta, "musica");
  if (!local && !fs.existsSync(musica)) await baixar(musicaUrl, musica);
  const d = await duracao(voz);
  const trilha = await trilhaComLoop(musica, d, pasta, nome);
  await ffmpeg([
    "-i", voz, "-i", trilha, "-filter_complex",
    `[1:a]atrim=0:${d.toFixed(3)},aformat=channel_layouts=stereo,volume=${musicaDb}dB,afade=t=out:st=${Math.max(0, d - 1.5).toFixed(3)}:d=1.5[m];` +
      `[0:a]asplit=2[v][sc];[m][sc]sidechaincompress=threshold=0.02:ratio=8:attack=20:release=500[md];` +
      `[v][md]amix=inputs=2:normalize=0,loudnorm=I=-14:TP=-1.5:LRA=11[s]`,
    "-map", "[s]", "-t", d.toFixed(3), "-ar", "44100", "-ac", "2", saida,
  ]);
  return saida;
}

async function codificar(video, audio, ass, saida, maxMB, extraVf = "") {
  const dur = await duracao(audio);
  const kbps = Math.max(800, Math.min(4000, Math.floor(((maxMB * 0.92 * 8 * 1024) / dur) - 192)));
  await ffmpeg([
    "-i", video, "-i", audio,
    ...(ass ? ["-vf", `${extraVf}ass=${ass}:fontsdir=${FONTES}`] : extraVf ? ["-vf", extraVf.replace(/,$/, "")] : []),
    "-c:v", "libx264", "-preset", "medium", "-crf", "21", "-maxrate", `${kbps}k`, "-bufsize", `${kbps * 2}k`, "-pix_fmt", "yuv420p",
    "-c:a", "aac", "-b:a", "160k", "-movflags", "+faststart", "-shortest", saida,
  ]);
}

/** Recorta as cenas escolhidas do vídeo horizontal e monta um corte vertical 9:16 (fundo desfocado + quadro
 * central, título nos 3 primeiros segundos, cartela final de 3 s). Corpo de até 75 s. */
async function montarCorte(pedido, e, d, tempos, pasta, lista) {
  const sel = d.cenas_ids.map((id) => tempos.find((x) => x.cena === String(id))).filter(Boolean);
  if (!sel.length) throw new Error(`corte ${d.id}: nenhuma cena encontrada`);
  const nome = d.legado ? "short" : `corte-${d.id}`;
  const sp = path.join(pasta, nome);
  fs.mkdirSync(sp, { recursive: true });
  const regras = [];
  const sv = path.join(sp, "v.mp4"), sa = path.join(sp, "a.wav");
  await ffmpeg(["-f", "concat", "-safe", "0", "-i", lista(sel.map((x) => x.clipe), `${nome}/v.txt`), "-c", "copy", sv]);
  await ffmpeg(["-f", "concat", "-safe", "0", "-i", lista(sel.map((x) => x.audio), `${nome}/a.txt`), "-c", "copy", sa]);
  const corpo = Math.min(d.legado ? 57 : 75, sel.reduce((s, x) => s + (x.fim - x.inicio), 0));
  const fim = 3;
  // vídeo vertical: fundo desfocado + quadro central; título nos 3 primeiros segundos; cartela final
  const tit = path.join(sp, "titulo.txt");
  fs.writeFileSync(tit, String(d.titulo || "").replace(/\\n/g, "\n"));
  const cartTxt = path.join(sp, "cartela.txt");
  fs.writeFileSync(cartTxt, quebrar(d.cartela_final || CARTELA_FINAL_SHORT, 22));
  const vert = path.join(sp, "vert.mp4");
  await ffmpeg([
    "-i", sv, "-f", "lavfi", "-i", `color=c=0x2b1650:s=1080x1920:r=${FPS}:d=${fim}`,
    "-filter_complex",
    `[0:v]trim=0:${corpo.toFixed(3)},setpts=PTS-STARTPTS,split=2[a][b];` +
      `[a]scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,boxblur=24:2,eq=brightness=-0.12[fundo];` +
      `[b]scale=1080:-2[frente];[fundo][frente]overlay=0:(H-h)/2,` +
      `drawtext=fontfile=${FONTE}:textfile=${tit}:fontcolor=white:fontsize=68:line_spacing=14:text_align=C:borderw=5:bordercolor=black:x=(w-text_w)/2:y=230:enable='lt(t,3)',setsar=1,format=yuv420p[corpo];` +
      `[1:v]drawbox=x=0:y=ih*0.3:w=iw:h=ih*0.4:color=0x7c3aed@0.35:t=fill,drawtext=fontfile=${FONTE}:textfile=${cartTxt}:fontcolor=white:fontsize=70:line_spacing=18:text_align=C:x=(w-text_w)/2:y=(h-text_h)/2,fade=t=in:st=0:d=0.3,setsar=1,format=yuv420p[fim];` +
      `[corpo][fim]concat=n=2:v=1:a=0[v]`,
    "-map", "[v]", "-an", "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-r", String(FPS), vert,
  ]);
  const sa2 = path.join(sp, "a2.wav");
  await ffmpeg(["-i", sa, "-af", `atrim=0:${corpo.toFixed(3)},afade=t=out:st=${Math.max(0, corpo - 0.4).toFixed(3)}:d=0.4,apad`, "-t", (corpo + fim).toFixed(3), "-ar", "44100", "-ac", "2", sa2]);
  const smix = await mixarAudio(sa2, e.musica_url, Number(e.musica_volume ?? -20), sp, "short");
  // legendas do short: as mesmas falas, deslocadas para a nova linha do tempo
  const legS = [];
  let base = 0;
  for (const x of sel) {
    for (const f of x.c.falas) for (const [a, b, txt] of legendasDaFala(f, base)) if (a < corpo) legS.push([a, Math.min(b, corpo), txt]);
    base += x.fim - x.inicio;
  }
  const sass = path.join(sp, "short.ass");
  fs.writeFileSync(sass, arquivoAss(legS, 1080, 1920, 64, 520));
  const saida = path.join(pasta, `${nome}.mp4`);
  await codificar(vert, smix, e.legenda_gravada === false ? null : sass, saida, 60);
  const conf = await conferir(saida, { dims: { W: 1080, H: 1920 }, duracaoEsperada: corpo + fim, maxMB: 60, rotulo: `${nome}_` });
  const ds = conf.resultado.duracao_seg;
  const [lo, hi] = d.legado ? [45, 60.5] : [50, 78.5];
  const minimo = Math.min(lo, corpo + fim - 0.5);
  conf.regras.push({ regra: `${nome}_duracao`, ok: ds >= minimo && ds <= hi, detalhe: `${ds} s (faixa ${minimo.toFixed(1)}–${hi} s)` });
  regras.push(...conf.regras);
  let url = null;
  if (!conf.regras.some((r) => !r.ok && /formato|tem_audio|tamanho/.test(r.regra))) url = await enviarArquivo(pedido.id, `${nome}.mp4`, saida);
  return { url, duracao_seg: ds, regras };
}

/** Monta video.mp4 + short.mp4, confere e entrega. clipes: Map cena -> arquivo local. */
export async function montarHistoria(pedido, plano, clipes, pasta, extras = {}) {
  const e = pedido.entrada || {};
  const vertical = e.aspecto === "9:16";
  [W, H] = vertical ? [1080, 1920] : [1280, 720];
  const regras = [];
  const segs = [], auds = [], legendas = [], tempos = [], parados = [], timelineFalas = [], avisos = [];
  let aberturaS = 0;
  let t = 0;
  await progresso(pedido.id, "montagem", 70, `Montando ${plano.length} cenas`);
  for (let i = 0; i < plano.length; i++) {
    const c = plano[i];
    const nome = `cena-${String(i).padStart(3, "0")}`;
    log(`montagem ${i + 1}/${plano.length}: cena ${c.id} (${c.tipo}, ${Number(c.durCena).toFixed(2)} s${c.congelado > 0.05 ? `, congela ${c.congelado.toFixed(2)} s` : ""})`);
    let seg;
    if (c.tipo === "cartela") {
      seg = await segmentoCartela(c.texto_cartela || "", c.durCena, pasta, nome);
      parados.push({ inicio: t, fim: t + c.durCena });
    } else if (c.tipo === "imagem") {
      const arquivo = await baixar(c.imagem_url, path.join(pasta, `${nome}-imagem`));
      seg = await renderizarImagem(arquivo, c.durCena, pasta, nome, c.ken_burns, { W, H, FPS, FADE });
      parados.push({ inicio: t, fim: t + c.durCena }); // imagem parada é intencional
    } else {
      const arq = clipes.get(c.id);
      if (!arq) throw new Error(`cena ${c.id}: clipe não foi gerado pela GPU`);
      const real = await duracao(arq);
      // Clipe gerado antes (API de geração) pode ter duração prevista por estimativa: com até 1 s de
      // diferença, a cena se ajusta ao clipe real (mais curto → congela o fim; mais longo → a cena cresce).
      const previsto = c.durClipe;
      const pediuCorte = Number(c.corte_inicio_s ?? 0) > 0 || c.corte_fim_s !== undefined || c.duracao_s !== undefined;
      if (pediuCorte) {
        const corte = calcularCorteClipe(real, c);
        c.corteAplicado = true;
        c.corte_inicio_s = corte.inicio;
        c.corte_fim_s = corte.fim;
        c.durClipe = c.durCena = corte.duracao;
        c.congelado = 0; // corte explícito nunca ganha preenchimento/congelamento
        if (c.voz_nativa) {
          c.arquivoClipe = arq;
          for (const f of c.falas) f.dur = Math.max(0.5, c.durCena - 0.5);
        }
        log(`corte cena ${c.id}: inicio=${corte.inicio.toFixed(3)} fim=${corte.fim.toFixed(3)} duracao_real_clipe=${real.toFixed(3)}`);
        if (corte.aviso) { avisos.push(`cena ${c.id}: ${corte.aviso}`); log(`aviso corte cena ${c.id}: ${corte.aviso}`); }
        regras.push({ regra: `clipe_corte_cena_${c.id}`, ok: true, detalhe: `${corte.inicio.toFixed(2)}–${corte.fim.toFixed(2)} s de ${real.toFixed(2)} s` });
      } else {
        if (c.voz_nativa) {
          c.durClipe = c.durCena = Math.min(real, CLIPE_MAX + 0.5);
          c.congelado = 0;
          c.arquivoClipe = arq;
          for (const f of c.falas) f.dur = Math.max(0.5, c.durCena - 0.5);
        } else if (c.clipePronto && Math.abs(real - previsto) <= 1) {
          c.durClipe = Math.min(real, CLIPE_MAX + 0.5);
          if (!c.falas.length) c.durCena = c.durClipe; // sem fala: a cena acompanha o clipe
          c.congelado = Math.max(0, c.durCena - c.durClipe);
        }
        const ok = Math.abs(real - c.durClipe) <= 0.15;
        regras.push({ regra: `clipe_duracao_cena_${c.id}`, ok, detalhe: `${real.toFixed(2)} s (previsto ${previsto.toFixed(2)} s)` });
      }
      seg = await segmentoClipe(arq, c, pasta, nome);
      if (c.congelado > 0.05) parados.push({ inicio: t + c.durClipe, fim: t + c.durCena });
    }
    c.durCena = await duracao(seg); // duração real do segmento final
    segs.push(seg);
    const audio = await audioCena(c, pasta, nome);
    auds.push(audio);
    if (c.voz_nativa && e.legenda_gravada === true && !c.falas.some(f => f.texto?.trim())) {
      const aviso = `cena ${c.id}: legenda solicitada sem transcrição; informe falas`; avisos.push(aviso);
      regras.push({ regra: `legenda_texto_cena_${c.id}`, ok: false, detalhe: aviso }); log(aviso);
    }
    if (c.voz_nativa) {
      c.arquivoAudioCena = audio; // já cortado: os tempos detectados começam no início do trecho
      try { await medirFalasNativas(c); } catch (err) { log(`legenda: ${String(err?.message || err)}; usando tempo estimado`); }
    }
    for (const f of c.falas) timelineFalas.push({ cena: c.id, falante: f.falante, texto: f.texto, inicio_s: t + (f.inicio || 0), fim_s: Math.min(t + c.durCena, t + (f.inicio || 0) + (f.dur || c.durCena)), timing_origem: f.timing_origem || "estimado" });
    for (const f of c.falas) legendas.push(...legendasDaFala(f, t).map(([a, b, txt]) => [a, Math.min(b, t + c.durCena), txt]).filter(([a, b]) => b > a));
    tempos.push({ cena: c.id, inicio: t, fim: t + c.durCena, clipe: seg, audio: auds[auds.length - 1], c });
    t += c.durCena;
  }
  const lista = (arqs, n) => { const f = path.join(pasta, n); fs.writeFileSync(f, arqs.map((s) => `file '${s}'`).join("\n")); return f; };
  const video = path.join(pasta, "historia-v.mp4"), voz = path.join(pasta, "historia-a.wav");
  await ffmpeg(["-f", "concat", "-safe", "0", "-i", lista(segs, "v.txt"), "-c", "copy", video]);
  await ffmpeg(["-f", "concat", "-safe", "0", "-i", lista(auds, "a.txt"), "-c", "copy", voz]);
  let vozFx = voz, musicaPrincipal = e.musica_url;
  if (Array.isArray(e.efeitos) && e.efeitos.length) {
    const fx = await montarEfeitos(e.efeitos, tempos, t, pasta);
    if (fx) {
      vozFx = path.join(pasta, "historia-a-fx.wav");
      await ffmpeg(["-i", voz, "-i", fx, "-filter_complex", "[0:a][1:a]amix=inputs=2:normalize=0:duration=first[s]", "-map", "[s]",
        "-ar", "44100", "-ac", "2", vozFx], { timeoutMin: 3 });
    }
  }
  if (Array.isArray(e.trilhas) && e.trilhas.length) {
    const tr = await montarTrilhas(e.trilhas, tempos, t, pasta);
    if (tr) musicaPrincipal = tr;
  }
  const mix = await mixarAudio(vozFx, musicaPrincipal, Number(e.musica_volume ?? -20), pasta, "historia");
  const ass = path.join(pasta, "historia.ass");
  fs.writeFileSync(ass, vertical ? arquivoAss(legendas, W, H, 64, 520) : arquivoAss(legendas, W, H, 48, 36));
  const final = path.join(pasta, "video.mp4");
  await codificar(video, mix, e.legenda_gravada === false ? null : ass, final, 90);

  await progresso(pedido.id, "conferencia", 85, "Conferindo o vídeo");
  const conf = await conferir(final, { dims: { W, H }, duracaoEsperada: t, tempos, maxMB: 90, paradoPermitido: parados });
  regras.push(...conf.regras);

  // ---- cortes verticais 9:16 (1 short legado ou N cortes, ex.: antes/junto/depois do Histórias) ----
  const defs = Array.isArray(e.cortes_verticais) && e.cortes_verticais.length
    ? e.cortes_verticais.map((c, i) => ({ id: String(c.id || `corte-${i + 1}`), cenas_ids: c.cenas_ids || [], titulo: c.titulo || e.titulo, cartela_final: c.chamada || c.cartela_final, legado: false }))
    : e.short?.cenas_ids?.length ? [{ id: "short", cenas_ids: e.short.cenas_ids, titulo: e.short.titulo || e.titulo, cartela_final: e.short.cartela_final, legado: true }] : [];
  const cortes = [];
  if (!vertical) {
    for (const d of defs) {
      try {
        const r = await montarCorte(pedido, e, d, tempos, pasta, lista);
        regras.push(...r.regras);
        cortes.push({ id: d.id, url: r.url, duracao_seg: r.duracao_seg });
      } catch (err) {
        regras.push({ regra: `corte_${d.id}`, ok: false, detalhe: String(err?.message || err).slice(0, 300) });
      }
    }
  }
  const shortUrl = cortes.find((c) => c.id === "short")?.url ?? cortes[0]?.url ?? null;
  const confShort = { resultado: { duracao_seg: cortes.find((c) => c.url === shortUrl)?.duracao_seg } };

  // vinheta da série no início (só 16:9): vem do pedido como abertura_url; a conferência acima é do episódio
  if (e.abertura_url && !vertical && conf.status !== "falhou") {
    try {
      const ab = path.join(pasta, "abertura.mp4"), comAb = path.join(pasta, "video-com-abertura.mp4");
      await baixar(e.abertura_url, ab);
      await ffmpeg(["-i", ab, "-i", final, "-filter_complex",
        `[0:v]scale=${W}:${H}:force_original_aspect_ratio=decrease,pad=${W}:${H}:(ow-iw)/2:(oh-ih)/2,fps=30,format=yuv420p,setsar=1[v0];` +
        `[1:v]scale=${W}:${H},fps=30,format=yuv420p,setsar=1[v1];` +
        `[0:a]aresample=48000,aformat=channel_layouts=stereo[a0];[1:a]aresample=48000,aformat=channel_layouts=stereo[a1];` +
        `[v0][a0][v1][a1]concat=n=2:v=1:a=1[v][a]`,
        "-map", "[v]", "-map", "[a]", "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-c:a", "aac", "-b:a", "192k",
        "-movflags", "+faststart", comAb], { timeoutMin: 8 });
      fs.renameSync(comAb, final);
      aberturaS = await duracao(ab);
      regras.push({ regra: "vinheta_inicio", ok: true, detalhe: `vinheta de ${(await duracao(ab)).toFixed(1)} s adicionada` });
    } catch (err) {
      regras.push({ regra: "vinheta_inicio", ok: false, detalhe: String(err?.message || err).slice(0, 300) });
    }
  }

  const falhas = regras.filter((r) => !r.ok);
  const graves = conf.status === "falhou";
  const status = graves ? "falhou" : falhas.length ? "revisar" : "pronto";
  let video_url = null, legendaUrl = null;
  const timelineFinal = timelineFalas.map((f) => ({ ...f, inicio_s: f.inicio_s + aberturaS, fim_s: f.fim_s + aberturaS }));
  const srt = path.join(pasta, "legendas.pt-BR.srt");
  fs.writeFileSync(srt, srtDaTimeline(timelineFinal), "utf8");
  if (!graves) {
    await progresso(pedido.id, "entrega", 95, "Enviando o vídeo");
    video_url = await enviarArquivo(pedido.id, "video.mp4", final);
    try { legendaUrl = await enviarArquivo(pedido.id, "legendas.pt-BR.srt", srt, "application/x-subrip"); } catch (err) { log(`legenda: envio falhou ${String(err?.message || err)}`); }
  }
  log(`historia ${pedido.id.slice(0, 8)}…: ${status} (${t.toFixed(1)} s)`);
  return {
    status,
    resultado: { ...conf.resultado, legendas: { "pt-BR": legendaUrl }, timeline_falas: timelineFinal, ...(avisos.length ? { avisos } : {}), legenda_gravada: e.legenda_gravada !== false && legendas.length > 0 && !regras.some(r => /^legenda_texto_/.test(r.regra) && !r.ok), abertura_s: aberturaS, video_url, short_url: shortUrl, short_duracao_seg: confShort?.resultado?.duracao_seg, cortes, cenas: plano.length, ...extras },
    conferencia: { regras },
    erro: falhas.length ? falhas.map((r) => `${r.regra}: ${r.detalhe}`).join("; ").slice(0, 1000) : null,
  };
}
