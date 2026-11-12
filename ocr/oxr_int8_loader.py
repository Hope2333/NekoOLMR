"""OXR INT8 (weight-only) loader.

Format: safetensors where every quantized nn.Linear becomes
  <path>.weight -> int8  [out, in]
  <path>.scale  -> float32 [out, 1]
All other tensors keep their original dtype (bf16), except ViT `mlp.fc2`
which stays bf16 by policy (mirrors Bonsai2 mmproj keeping ffn_down at F16).
"""
import json, os, sys
import torch, torch.nn as nn, torch.nn.functional as F


class Int8Linear(nn.Module):
    def __init__(self, in_features, out_features, bias=False, dtype=torch.bfloat16):
        super().__init__()
        self.in_features = in_features
        self.out_features = out_features
        self.weight = nn.Parameter(torch.empty(out_features, in_features, dtype=torch.int8), requires_grad=False)
        self.scale = nn.Parameter(torch.empty(out_features, 1, dtype=torch.float32), requires_grad=False)
        if bias:
            self.bias = nn.Parameter(torch.empty(out_features, dtype=dtype), requires_grad=False)
        else:
            self.register_parameter("bias", None)

    def forward(self, x):
        w = self.weight.to(x.dtype) * self.scale.to(x.dtype)
        b = self.bias.to(x.dtype) if self.bias is not None else None
        return F.linear(x, w, b)

    def extra_repr(self):
        return f"in={self.in_features}, out={self.out_features}, int8"


def should_quantize(name: str) -> bool:
    if name.endswith("mlp.fc2"):      # ViT down-projection: keep bf16 (Bonsai2 ffn_down policy)
        return False
    if "norm" in name.lower():
        return False
    return True


def load_oxr_int8(model_dir: str, quant_dir: str, device="cpu", dtype=torch.bfloat16):
    from safetensors.torch import load_file
    sys.path.insert(0, model_dir)
    from _oxrpkg.configuration_oxr import OXRConfig
    from _oxrpkg.modeling_oxr import OXR

    meta = json.load(open(os.path.join(quant_dir, "int8_meta.json")))
    sd = load_file(os.path.join(quant_dir, "model_int8.safetensors"))

    prev = torch.get_default_dtype()
    torch.set_default_dtype(dtype)
    try:
        cfg = OXRConfig.from_pretrained(model_dir, trust_remote_code=False)
        cfg.name_or_path = model_dir  # OXR.__init__ builds tokenizer from this
        net = OXR(cfg)
    finally:
        torch.set_default_dtype(prev)

    # swap target linears for Int8Linear (names come from the maker's meta)
    for path in meta["quantized"]:
        parent_path, _, child = path.rpartition(".")
        parent = net.get_submodule(parent_path) if parent_path else net
        lin = getattr(parent, child)
        il = Int8Linear(lin.in_features, lin.out_features, lin.bias is not None, dtype=dtype)
        setattr(parent, child, il)

    missing, unexpected = net.load_state_dict(sd, strict=False, assign=True)
    if missing or unexpected:
        raise RuntimeError(f"state_dict mismatch: missing={missing[:5]} unexpected={unexpected[:5]}")
    net = net.to(device).eval()
    net.indicator_token_indices = torch.arange(
        net.config.visual_vocab_size - 4, net.config.visual_vocab_size, dtype=torch.long, device=device)
    tok = net.text_tokenizer
    if tok.pad_token_id is None:
        tok.pad_token = tok.eos_token
    return net, tok, meta
