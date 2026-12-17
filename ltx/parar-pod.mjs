// Desliga (termina) UM pod específico da fábrica que ficou travado ao ligar.
// Uso: workflow "RunPod — consulta" com script=parar-pod.mjs. O id fica fixo aqui para não atingir outro pod.
const KEY = process.env.RUNPOD_API_KEY;
const ALVO = "44nhq990hya4d6"; // 17/12: L40S presa em "ligando" sem sinal desde 19:36 UTC
const gql = async (query) => {
  const r = await fetch(`https://api.runpod.io/graphql?api_key=${KEY}`, {
    method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ query }),
  });
  return r.json().catch(() => ({ erro: r.status }));
};
const lista = await gql(`query { myself { pods { id name desiredStatus } } }`);
const pod = (lista.data?.myself?.pods || []).find((p) => p.id === ALVO);
if (!pod) { console.log(`pod ${ALVO} não existe mais`); process.exit(0); }
if (pod.name !== "df-gpu-servidor") { console.log(`pod ${ALVO} não é servidor da fábrica (${pod.name}); nada feito`); process.exit(1); }
console.log(`antes: ${pod.id} ${pod.desiredStatus}`);
const r = await gql(`mutation { podTerminate(input: { podId: "${ALVO}" }) }`);
console.log("terminar:", JSON.stringify(r).slice(0, 300));
const depois = await gql(`query { myself { pods { id name desiredStatus } } }`);
console.log("depois:", JSON.stringify((depois.data?.myself?.pods || []).filter((p) => p.name === "df-gpu-servidor")));
