"""Local MLX inference for the 3DAIGC/LAM-20K safetensors checkpoint.

Architecture: He et al., LAM (SIGGRAPH 2025), https://github.com/aigc3d/LAM.
No remote code or pickle loading. Inputs are a single RGB crop in [0,1].
"""

from __future__ import annotations

import numpy as np


def _attention(mx, q, k, v):
    """Tile only queries. Every query still attends to every key."""
    chunks = []
    for start in range(0, q.shape[2], 1024):
        result = mx.fast.scaled_dot_product_attention(
            q[:, :, start : start + 1024], k, v, scale=0.125
        )
        chunks.append(result)
        mx.eval(result)
    return mx.concatenate(chunks, axis=2).transpose(0, 2, 1, 3).reshape(1, -1, 1024)


class LAM:
    def __init__(self, path):
        import mlx.core as mx
        from safetensors import safe_open

        self.mx = mx
        mx.set_cache_limit(512 * 1024**2)
        self.weights = {}
        with safe_open(str(path), framework="numpy") as data:
            for name in data.keys():  # noqa: SIM118 - safetensors reader
                if name.startswith("renderer.flame_model."):
                    continue
                tensor = mx.array(data.get_tensor(name))
                if name != "pcl_embed.basis":
                    tensor = tensor.astype(mx.float16)
                self.weights[name] = tensor
                mx.eval(tensor)
            self.template = data.get_tensor("renderer.flame_model.v_template_up").copy()
            self.faces = data.get_tensor("renderer.flame_model.faces_up").copy()
        if self.template.shape != (20018, 3) or self.faces.shape != (39904, 3):
            raise ValueError("Use the LAM-20K checkpoint")

    def linear(self, x, prefix):
        w = self.weights[prefix + ".weight"]
        if w.ndim == 4:
            w = w[:, :, 0, 0]
        return self.mx.addmm(self.weights[prefix + ".bias"], x, w.T)

    def norm(self, x, prefix, eps=1e-6):
        return self.mx.fast.layer_norm(
            x, self.weights[prefix + ".weight"], self.weights[prefix + ".bias"], eps
        )

    def encode(self, image):
        import mlx.nn as nn

        mx = self.mx
        p = "encoder.model."
        patches = mx.conv2d(
            image, self.weights[p + "patch_embed.proj.weight"].transpose(0, 2, 3, 1), stride=14
        )
        patches = patches.reshape(1, 1369, 1024) + self.weights[p + "patch_embed.proj.bias"]
        x = (
            mx.concatenate([self.weights[p + "cls_token"], patches], axis=1)
            + self.weights[p + "pos_embed"]
        )
        x = mx.concatenate([x[:, :1], self.weights[p + "register_tokens"], x[:, 1:]], axis=1)
        outputs = []
        for i in range(24):
            b = f"{p}blocks.{i}."
            qkv = self.linear(self.norm(x, b + "norm1"), b + "attn.qkv")
            q, k, v = mx.split(qkv, 3, axis=-1)
            result = _attention(
                mx, *(y.reshape(1, -1, 16, 64).transpose(0, 2, 1, 3) for y in (q, k, v))
            )
            x = x + self.linear(result, b + "attn.proj") * self.weights[b + "ls1.gamma"]
            f = nn.gelu(self.linear(self.norm(x, b + "norm2"), b + "mlp.fc1"))
            x = x + self.linear(f, b + "mlp.fc2") * self.weights[b + "ls2.gamma"]
            if i in (4, 11, 17, 23):
                y = self.norm(x[:, 5:], p + "norm")
                outputs.append(self.linear(y, f"encoder.fusion_head.projects.{len(outputs)}"))
        return self.linear(mx.concatenate(outputs, axis=-1), "encoder.fusion_head.output_conv")

    def decode(self, features):
        import mlx.nn as nn

        mx = self.mx
        points = mx.array(self.template)[None]
        angles = points @ self.weights["pcl_embed.basis"]
        embedding = mx.concatenate([mx.sin(angles), mx.cos(angles), points], axis=-1)
        x = self.norm(
            self.linear(embedding.astype(mx.float16), "pcl_embed.mlp"), "pcl_embed.norm", 1e-5
        )
        context = self.linear(features, "transformer.linear_cond_proj")
        for i in range(10):
            layer = f"transformer.layers.{i}."
            a = layer + "attn."
            points_norm = self.norm(x, layer + "norm1", 1e-5)
            context_norm = self.norm(context, layer + "norm1_context", 1e-5)
            qkv = []
            for label in "qkv":
                q1 = self.linear(points_norm, a + "to_" + label).reshape(1, -1, 16, 64)
                q2 = self.linear(context_norm, a + "add_" + label + "_proj").reshape(1, -1, 16, 64)
                if label != "v":
                    q1 = mx.fast.rms_norm(q1, self.weights[a + "norm_" + label + ".weight"], 1e-6)
                    q2 = mx.fast.rms_norm(
                        q2, self.weights[a + "norm_added_" + label + ".weight"], 1e-6
                    )
                qkv.append(mx.concatenate([q1, q2], axis=1).transpose(0, 2, 1, 3))
            result = _attention(mx, *qkv)

            def feed(y, name):
                norm = mx.fast.layer_norm(y, None, None, 1e-6)
                hidden = nn.gelu_approx(self.linear(norm, name + ".net.0.proj"))
                return y + self.linear(hidden, name + ".net.2")

            x = feed(x + self.linear(result[:, :20018], a + "to_out.0"), layer + "ff")
            if i != 9:
                context = feed(
                    context + self.linear(result[:, 20018:], a + "to_add_out"), layer + "ff_context"
                )
            mx.eval(x, context)
        return self.norm(x, "transformer.norm")[0]

    def predict(self, image):
        import mlx.nn as nn

        mx = self.mx
        if image.shape != (518, 518, 3) or image.dtype != np.uint8:
            raise ValueError("Expected a 518-pixel square RGB image")
        x = self.decode(self.encode(mx.array(image)[None].astype(mx.float16) / 255))
        for i in (0, 2, 4):
            x = self.linear(x, f"renderer.mlp_net.layers.{i}")
            if i != 4:
                x = nn.silu(x)

        def head(name):
            return self.linear(x, "renderer.gs_net.out_layers." + name).astype(mx.float32)

        xyz = mx.array(self.template) + 0.2 * (mx.sigmoid(head("xyz")) - 0.5)
        rgb = mx.sigmoid(head("shs"))
        logit = head("opacity")
        sigma = mx.minimum(mx.exp(head("scaling")), 0.01)
        rot = head("rotation")
        rot = rot / mx.maximum(mx.linalg.norm(rot, axis=1, keepdims=True), 1e-8)
        values = np.array(mx.concatenate([xyz, rgb, logit, sigma, rot], axis=1))
        if not np.isfinite(values).all():
            raise ValueError("Non-finite LAM output")
        return values
