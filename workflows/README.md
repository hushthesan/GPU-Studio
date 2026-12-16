# VideoStudio — workflow

`wan_animate_native.json` is QuantStack's own official example workflow for
Wan2.2-Animate-14B (fetched from
`QuantStack/Wan2.2-Animate-14B-GGUF/example_workflow/wan animate native.json`
on Hugging Face, byte-identical length verified: 97 967 bytes), adapted for
this project:

- `UnetLoaderGGUF` (node 85) now points at `Wan2.2-Animate-14B-Q5_K_S.gguf`
  (the quant Dockerfile.video actually bakes in), not the example's own
  `Wan2_2_Animate_14B_Q8_0.gguf`.
- `Int` "frames" (node 93) changed from `33` (~2.1s @16fps) to `48`
  (3s @16fps) as the default output length.
- `VHS_LoadVideo` (node 79) `frame_load_cap` raised from `33` to `80`
  (5s @16fps) so a longer reference clip isn't truncated below the hard
  cap — the generated length is still controlled by node 93/the `length`
  input, which a user can raise up to 80 in ComfyUI's own UI. **This 5s
  cap is not enforced by the graph itself** (ComfyUI doesn't expose a
  per-instance max on a plain `Int` widget) — if a hard server-side cap is
  required, enforce it in `gateway/video_proxy.py` by rejecting a submitted
  "frames" value above 80, not in the workflow file.
- `CLIPLoader`/`VAELoader` already matched what the Dockerfile bakes once
  the VAE filename was corrected (see `Dockerfile.video`: this model uses
  Wan2.1's VAE, `wan_2.1_vae.safetensors`, not `wan2.2_vae.safetensors`
  — confirmed against this exact workflow's own `VAELoader` node).
- Width/height (`INTConstant` nodes titled "Width"=480 / "Height"=832) were
  already vertical 9:16 in the example as shipped — no change needed.
- The graph's `background_video`/`character_mask` inputs on the
  `WanAnimateToVideo` node are wired by default (Mix / character-replacement
  mode: the character image replaces the filmed person while keeping the
  reference video's own background — matching "manipuler un ordinateur"
  staying visually consistent with what was actually filmed). Pure Move
  mode (character animated with no background compositing) is a one-step
  change in ComfyUI itself — disconnect those two inputs on
  `WanAnimateToVideo` — not attempted here since it can't be validated
  without a running ComfyUI instance.

**Needs a real-device smoke test** (flagging per the no-guessing rule,
since this repo has no way to execute a ComfyUI graph to verify it):
- That the graph actually loads and runs end-to-end against the exact
  custom node versions `Dockerfile.video` clones (`ComfyUI-GGUF`,
  `ComfyUI-KJNodes`, `ComfyUI-segment-anything-2`, `ComfyUI-WanVideoWrapper`,
  `ComfyLiterals`, `comfyui_controlnet_aux`, `ComfyUI-VideoHelperSuite`).
- That `PathchSageAttentionKJ` (sic — that's the real node class name)
  doesn't require a SageAttention wheel beyond what the base
  `comfyui-api` image already ships; if it errors, bypass/remove that node
  first before touching anything else.
- That peak VRAM across the whole graph (GGUF UNET + text encoder + SAM2 +
  DWPose) stays under 24GB on the actual RTX 3090 target.
