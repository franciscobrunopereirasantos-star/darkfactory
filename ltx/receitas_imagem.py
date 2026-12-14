# Receitas de imagem no ComfyUI v0.48.0 (H3-Image, Qwen-Image 2.1 e FLUX 3 Klein).
# Copiadas de ferramentas-gratis/benchmark-imagens/rodar_imagens.py (teste às cegas de 14/12) SEM mudar passos,
# sampler nem sigmas. Só o que muda por job: texto, referências, semente e tamanho.
from pathlib import Path

D, T, V = "diffusion_models", "text_encoders", "vae"
KL = "ml-resources/flux-3-image-klein-comfy"
Q2 = "Comfy-Org/Qwen-Image-2.1"
H3 = "Comfy-Org/MiniMax-H3-Image"

# modelo da Fábrica: (nome na receita, [(repositório, caminho, pasta do ComfyUI)])
MODELOS = {
    "klein-gpu": ("klein", [(KL, f"{D}/flux3-image-klein-int8-convrot.safetensors", D),
                            (KL, f"{T}/qwen3vl_4b_int8_convrot.safetensors", T),
                            (KL, f"{V}/flux2-vae.safetensors", V)]),
    "qwen21-gpu": ("qwen21", [(Q2, f"{D}/qwen_image_2.1_turbo_int8_convrot.safetensors", D),
                              (Q2, f"{T}/qwen3vl_8b_int8_convrot.safetensors", T),
                              (Q2, f"{V}/qwen_image_2.1_vae_bf16.safetensors", V)]),
    "h3-image-gpu": ("h3image", [(H3, f"{D}/minimax_h3_image_pruned_int8_convrot.safetensors", D),
                                 (H3, f"{T}/qwen3vl_32b_minimax_h3_int8_convrot.safetensors", T),
                                 (H3, f"{V}/minimax_h3_image_vae_fp16.safetensors", V)]),
}
PASSOS = {"klein": 16, "qwen21": 8, "h3image": 6}  # o que cada receita usa (qwen21: 8 sigmas manuais)
# H3-Image é afinado para 4 megapixels: gera em 2x e a Fábrica reduz para o tamanho pedido antes de enviar.
ESCALA = {"h3image": 2}


def receita(modelo, texto, refs, seed, W, H, prefixo="df"):
    """Grafo no formato da API do ComfyUI. `refs` = nomes de arquivo já colocados em ComfyUI/input."""
    m = MODELOS[modelo][0]
    arqs = MODELOS[modelo][1]
    g = {}

    def no(tipo, **e):
        k = str(len(g) + 1)
        g[k] = {"class_type": tipo, "inputs": e}
        return k

    def o(k, s=0):
        return [k, s]
    imgs = [no("LoadImage", image=r) for r in refs]

    def ims(f):
        return {f(i): o(k) for i, k in enumerate(imgs, 1)}
    unet = Path(arqs[0][1]).name
    mod = no("UNETLoader", unet_name=unet, weight_dtype="default")
    vae = no("VAELoader", vae_name=next(Path(c).name for _, c, d in arqs if d == V))
    clip = no("CLIPLoader", clip_name=next(Path(c).name for _, c, d in arqs if d == T), device="default",
              type={"klein": "flux3", "h3image": "minimax"}.get(m, "qwen_image"))

    def ks(model, pos, neg, lat, passos, cfg):
        return no("KSampler", model=model, positive=pos, negative=neg, latent_image=lat, seed=seed, steps=passos, cfg=cfg,
                  sampler_name="euler", scheduler="simple", denoise=1.0)
    if m == "klein":
        c = no("CLIPTextEncode", clip=o(clip), text=texto)
        z = no("ConditioningZeroOut", conditioning=o(c))
        pos, neg = o(c), o(z)
        if refs:
            r = no("ReferenceMultiLatent", positive=pos, negative=neg, vae=o(vae), resolution="keep resolution",
                   **ims(lambda i: f"images.image{i-1}"))
            pos, neg = o(r, 0), o(r, 1)
        else:
            neg = o(no("CLIPTextEncode", clip=o(clip), text=""))
        s = ks(o(mod), pos, neg, o(no("EmptyFlux2LatentImage", width=W, height=H, batch_size=1)), 16, 1.0)
    elif m == "qwen21":
        c = no("TextEncodeQwenImage21", clip=o(clip), prompt=texto, negative_prompt="", vae=o(vae), resolution=1024,
               **ims(lambda i: f"images.image_{i}"))
        k = no("QwenImage21Cache", model=o(mod), device="auto", dtype="default")
        lat = o(c, 2) if refs else o(no("EmptyLatentImage", width=W, height=H, batch_size=1))
        s = no("SamplerCustomAdvanced", noise=o(no("RandomNoise", noise_seed=seed)),
               guider=o(no("CFGGuider", model=o(k), positive=o(c, 0), negative=o(c, 1), cfg=1.0)),
               sampler=o(no("KSamplerSelect", sampler_name="euler")), latent_image=lat,
               sigmas=o(no("ManualSigmas", sigmas="1.0, 0.978453, 0.95418, 0.926626, 0.89508, 0.845148, 0.704534, 0.414568, 0")))
    else:  # h3image: afinado para 4 megapixels
        c = no("MiniMaxH3ImageConditioning", clip=o(clip), vae=o(vae), prompt=texto, width=W * 2, height=H * 2,
               **ims(lambda i: f"images.image_{i}"))
        s = ks(o(mod), o(c, 0), o(no("ConditioningZeroOut", conditioning=o(c, 0))), o(c, 1), 6, 1.0)
    no("SaveImage", images=o(no("VAEDecode", samples=o(s), vae=o(vae))), filename_prefix=f"{prefixo}_{m}")
    return g


def conferir_nos(info, grafos):
    """Todo nó e toda entrada das receitas existem neste ComfyUI? (`info` = resposta de /object_info)"""
    ruins = set()
    for g in grafos:
        for n in g.values():
            d = info.get(n["class_type"])
            if not d:
                ruins.add(f"falta o nó {n['class_type']}")
                continue
            nomes = {**d["input"].get("required", {}), **d["input"].get("optional", {})}
            ruins |= {f"{n['class_type']} não tem a entrada {k}" for k in n["inputs"] if k.split(".")[0] not in nomes}
            ruins |= {f"{n['class_type']} exige {k}" for k, e in d["input"].get("required", {}).items()
                      if k not in {x.split(".")[0] for x in n["inputs"]} and "AUTOGROW" not in str(e[0])}
    return sorted(ruins)
