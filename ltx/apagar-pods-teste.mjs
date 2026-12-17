// Apaga (termina) os 3 pods de teste do wan2gp que ficaram parados na conta (OK do Francisco em 17/12).
// Ids fixos; só apaga se o nome começar com "wan2gp-benchmark-temp" e o pod não estiver rodando.
const KEY = process.env.RUNPOD_API_KEY;
const ALVOS = ["a12ctc4yu4mxuu", "a60gl7hap1nlce", "fa9eavfzd0s3gw"];
const gql = async (query) => {
  const r = await fetch(`https://api.runpod.io/graphql?api_key=${KEY}`, {
    method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ query }),
  });
  return r.json().catch(() => ({ erro: r.status }));
};
const pods = (await gql(`query { myself { pods { id name desiredStatus } } }`)).data?.myself?.pods || [];
for (const id of ALVOS) {
  const p = pods.find((x) => x.id === id);
  if (!p) { console.log(`${id}: não existe mais`); continue; }
  if (!p.name.startsWith("wan2gp-benchmark-temp") || p.desiredStatus === "RUNNING") {
    console.log(`${id}: ${p.name} ${p.desiredStatus} — fora da regra, nada feito`); continue;
  }
  const r = await gql(`mutation { podTerminate(input: { podId: "${id}" }) }`);
  console.log(`${id}: ${p.name} apagado`, JSON.stringify(r).slice(0, 120));
}
const depois = (await gql(`query { myself { pods { id name desiredStatus } } }`)).data?.myself?.pods || [];
console.log("restam:", JSON.stringify(depois));
